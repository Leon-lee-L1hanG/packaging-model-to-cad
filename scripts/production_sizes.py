"""Convert measured carton sizes to manufacturing dimensions using an on-device profile.

The input size is always ordered length, width, height. Material and box coefficients
come from the caller's local profile. Results contain dimensions for this job only.
"""
import json
import math
from pathlib import Path
import unicodedata

from title_profile import profile_path


KINDS = {"half_box", "full_box", "sleeve", "top_cap", "bottom_cap"}
# STEP measurements can have a sub-micrometre error at an integer or stock limit.
EPS = 1e-7


def production_profile_path():
    return profile_path().with_name("production-profile.json")


def load_production_profile(path=None):
    file = Path(path) if path is not None else production_profile_path()
    try:
        with file.open(encoding="utf-8-sig") as stream:
            return json.load(stream, object_pairs_hook=_unique_fields)
    except FileNotFoundError:
        return None
    except (UnicodeError, ValueError) as error:
        raise ValueError("本地生产参数文件格式错误。") from error


def _unique_fields(entries):
    record = {}
    for key, value in entries:
        if key in record:
            raise ValueError("参数字段重复。")
        record[key] = value
    return record


def _number(value, field):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{field} 需要有限数值。")
    return float(value)


def _vector(value, size, field):
    if not isinstance(value, (list, tuple)) or len(value) != size:
        raise ValueError(f"{field} 的尺寸项数不符。")
    return [_number(item, field) for item in value]


def _positive(values, field):
    if any(not math.isfinite(v) or v <= EPS for v in values):
        raise ValueError(f"{field} 换算后须为正数。")


def _normalized(text):
    return unicodedata.normalize("NFKC", text).strip().casefold()


def _material(profile, name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("模型与作业单没有可核对的板材标识。")
    materials = profile.get("materials")
    if not isinstance(materials, dict):
        raise ValueError("本地参数缺少材料表。")
    wanted = _normalized(name)
    matches = []
    for code, record in materials.items():
        if not isinstance(record, dict) or not isinstance(code, str):
            raise ValueError("本地材料行格式错误。")
        aliases = record.get("aliases", [])
        if not isinstance(aliases, list) or not all(isinstance(a, str) and a.strip() for a in aliases):
            raise ValueError("本地材料别名应为非空名称列表。")
        if any(_normalized(label) == wanted for label in [code, *aliases]):
            matches.append(record)
    if len(matches) != 1:
        raise ValueError("板材标识未在本地参数中唯一匹配。")
    return matches[0]


def _dimensions(rule, thickness, dimensions, datum, body_thickness, is_cap):
    outer_t = _vector(rule.get("outer_from_inner_t"), 3, "outer_from_inner_t")
    press_t = _vector(rule.get("production_from_inner_t"), 3, "production_from_inner_t")
    if datum == "body_inner":
        if not is_cap or not isinstance(dimensions, (list, tuple)) or len(dimensions) != 3:
            raise ValueError("body_inner 只用于由围框净长宽与盖自身内深计算天地盖。")
        body_t = _number(body_thickness, "body_thickness_mm")
        _positive([body_t], "配套围框板厚")
        fit_t = _vector(rule.get("body_to_cap_inner_t"), 2, "body_to_cap_inner_t")
        gap = _vector(rule.get("cap_clearance_mm", [0, 0]), 2, "cap_clearance_mm")
        sides = _vector(dimensions[:2], 2, "围框内长宽")
        _positive(sides, "围框内长宽")
        depth = dimensions[2] if dimensions[2] is not None else rule.get("default_inner_height_mm")
        inner = [side + body_t * k + g for side, k, g in zip(sides, fit_t, gap)]
        depth_basis = rule.get("body_cap_height_basis", "inner")
        if depth_basis not in ("inner", "production"):
            raise ValueError("配套盖高应明确为内深或生产折深。")
        depth = _number(depth,"配套盖高")
        inner.append(depth - press_t[2]*thickness if depth_basis=="production" else depth)
    else:
        if datum not in ("inner", "outer", "production"):
            raise ValueError("须明确测量基准 inner、outer、production 或 body_inner。")
        values = _vector(dimensions, 3, "模型尺寸")
        corrections = {"inner": [0, 0, 0], "outer": outer_t, "production": press_t}[datum]
        inner = [v - k * thickness for v, k in zip(values, corrections)]
    outer = [v + k * thickness for v, k in zip(inner, outer_t)]
    production = [v + k * thickness for v, k in zip(inner, press_t)]
    for values in [inner, outer, production]:
        _positive(values, "箱体尺寸")
    return inner, outer, production


def _half_flap_with_allowance(inner_width, allowance):
    base = inner_width / 2
    low, high = _vector(allowance, 2, "flap_allowance_mm")
    if low < 0 or high < low:
        raise ValueError("摇盖允许加量范围无效。")
    if low == high:
        return base + low
    rounded = math.ceil(base + low - EPS)
    if rounded > base + high + EPS:
        raise ValueError("摇盖在允许的加量区间内无法凑整，请核对生产取整规则。")
    return float(rounded)


def rounded_tail(span, trim):
    """Allow a half-millimetre adjustment to an existing, positive end reduction."""
    remaining = span - trim
    if trim <= 0 or remaining <= 0:
        return remaining
    # The CAD hinge solver merges coincident coordinates within 0.00001 mm.
    nearest = round(remaining)
    if 0 < nearest < span and abs(remaining - nearest) <= 1e-5:
        return float(nearest)
    whole = math.floor(remaining)
    if abs(remaining - whole - .5) > 1e-5:
        return remaining
    # Keep more material when both integers still leave a shortened panel.
    for candidate in (whole + 1, whole):
        if 0 < candidate < span - EPS:
            return float(candidate)
    return remaining


def calculate_production(profile, kind, material, dimensions_mm, *, datum="inner",
                         body_thickness_mm=None, pieces=None, seam_mm=None, flap_ends=2,
                         measured_flaps_mm=None, short_side_first=False):
    """Calculate each blank independently; review results must not drive a machine.

    For body_inner the input is the supporting sleeve's clear length and width, plus
    the cap depth in the configured inner or production datum (None uses its default). A supplied seam
    measurement is used only if the material table lacks a seam. 'production' inputs
    are untrimmed nominal score spans; a completed die never needs this conversion.
    A same-version flat supplies the extension beyond each end of the body band.
    """
    try:
        if not isinstance(profile, dict) or type(profile.get("schema_version")) is not int or profile["schema_version"] != 1:
            raise ValueError("缺少本机支持版本的生产参数。")
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError("未确认可换算的箱型。")
        board = _material(profile, material)
        kinds = profile.get("kinds")
        overrides = board.get("kinds", {})
        if not isinstance(kinds, dict) or not isinstance(overrides, dict):
            raise ValueError("本地箱型规则格式错误。")
        rule = kinds.get(kind)
        override = overrides.get(kind, {})
        if not isinstance(rule, dict) or not isinstance(override, dict):
            raise ValueError("缺少本箱型的生产换算规则。")
        rule = {**rule, **override}
        thickness = _number(board.get("thickness_mm"), "thickness_mm")
        limits = _vector(profile.get("sheet_limit_mm"), 2, "sheet_limit_mm")
        _positive([thickness, *limits], "板厚与板幅")
        raw_trim = board.get("end_trim_mm")
        trim = 0. if raw_trim is None else _number(raw_trim, "end_trim_mm")
        if trim < 0:
            raise ValueError("末段缩减量须非负。")
        is_cap = kind in ("top_cap", "bottom_cap")
        inner, outer, press = _dimensions(rule, thickness, dimensions_mm, datum, body_thickness_mm, is_cap)
        length, width, height = press
        flap_info = {}
        if pieces is not None and (type(pieces) is not int or pieces not in (1, 2)):
            raise ValueError("当前接头规则只支持一片或两片。")
        if is_cap:
            if pieces == 2:
                raise ValueError("多片盖需要独立的接头与开槽依据。")
            last_flap = rounded_tail(height, trim)
            if last_flap != height - trim:
                trim = height - last_flap
            _positive([last_flap], "盖末段")
            seam, flap = 0., height
            nominal = [length + 2 * flap, width + 2 * flap]
            blanks = [dict(panel_spans_mm=[length, width], last_flap_mm=last_flap,
                           blank_size_mm=[nominal[0]-trim, nominal[1]])]
        else:
            configured = board.get("seam_mm")
            seam = _number(seam_mm if configured is None else configured, "seam_mm")
            _positive([seam], "钉条")
            flap = 0.
            depths = []
            if kind != "sleeve":
                if type(flap_ends) is not int or flap_ends not in (1, 2):
                    raise ValueError("箱体摇盖的端数须依据模型指定。")
                if measured_flaps_mm is not None:
                    depths = _vector(measured_flaps_mm,flap_ends,"实测摇盖")
                    flap_info["flap_basis"] = "measured"
                elif kind == "full_box":
                    return dict(status="review", reason="全页箱摇盖深度需要同版平展或本件已核的工艺尺寸。",
                                production_mm=press, inner_mm=inner, outer_mm=outer, thickness_mm=thickness)
                else:
                    use_allowance = rule.get("use_material_flap_allowance",True)
                    if not isinstance(use_allowance,bool):
                        raise ValueError("use_material_flap_allowance 须为布尔值。")
                    allowance = board.get("flap_allowance_mm") if use_allowance else None
                    if allowance is None:
                        depth = width / 2
                        flap_info.update(flap_basis="reference",machine_hold_reasons=[
                            "摇盖按生产宽的一半画参考尺寸，须以同版平展或本件工艺核对。"])
                    else:
                        depth = _half_flap_with_allowance(inner[1],allowance)
                        flap_info["flap_basis"] = "allowance"
                    depths = [depth] * flap_ends
                _positive(depths, "摇盖")
                flap = max(depths)
            blank_height = height + sum(depths)
            nominal = [seam + 2 * (length + width), blank_height]
            split = any(size > limit + EPS for size, limit in zip(nominal, limits))
            if split and pieces == 1:
                raise ValueError("未扣减的整张生产展开超出本机板幅，不能指定为一片。")
            count = pieces if pieces is not None else (2 if split else 1)
            blanks = []
            pair = [width, length] if short_side_first else [length, width]
            last_panel = rounded_tail(pair[-1], trim)
            if last_panel != pair[-1] - trim:
                trim = pair[-1] - last_panel
            for _ in range(count):
                spans = pair * (2 if count == 1 else 1)
                spans[-1] = last_panel
                _positive(spans, "箱面末段")
                blanks.append(dict(panel_spans_mm=spans, blank_size_mm=[seam + sum(spans), blank_height]))
        too_large = any(any(size > limit + EPS for size, limit in zip(part["blank_size_mm"], limits))
                        for part in blanks)
        warning = "分件生产展开仍超出本机板幅，需核对排料及接头。" if too_large else ""
        return dict(status="review" if warning else "calculated", reason=warning, stock_warning=warning,
                    inner_mm=inner, outer_mm=outer, production_mm=press, thickness_mm=thickness,
                    seam_mm=seam, flap_mm=flap, end_trim_mm=trim, pieces=blanks, one_piece_size_mm=nominal, **flap_info)
    except ValueError as error:
        return dict(status="review", reason=str(error))
