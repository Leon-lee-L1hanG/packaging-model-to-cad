"""Write a DWG with an installed native converter and audit a fresh readback."""
from collections import Counter
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import re

from title_logo import BLOCK_NAME, logo_signature


def check_process_styles(doc):
    """Check both the process layer and every entity on it in the saved drawing."""
    counts = {"CUT": 0, "FOLD": 0}
    layers = {}
    for layer in doc.layers:
        name = layer.dxf.name
        match = re.fullmatch(r"P[1-9][0-9]*_(CUT|FOLD)", name, re.IGNORECASE)
        if not match:
            continue
        role = match[1].upper()
        aci = 7 if role == "CUT" else 1
        line_type = layer.dxf.linetype.upper()
        if (layer.dxf.color != aci or layer.dxf.hasattr("true_color") or
                layer.is_frozen() or layer.is_off() or not layer.dxf.plot):
            raise ValueError(f"{name} 图层的颜色或可见性错误。")
        if line_type != "CONTINUOUS" or any(t.code == 49 for t in doc.linetypes.get(line_type).pattern_tags.tags):
            raise ValueError(f"{name} 加工图层须使用 CONTINUOUS 实线。")
        layers[name.upper()] = (role, aci, line_type)
    if not layers or abs(doc.header.get("$LTSCALE",1)-1) > 1e-8:
        raise ValueError("工程图没有有效的加工图层或毫米线型比例。")
    for entity in doc.modelspace():
        name = entity.dxf.layer.upper()
        if name not in layers:
            continue
        role, aci, line_type = layers[name]
        if (entity.dxf.color not in (aci,256) or entity.dxf.hasattr("true_color") or
                entity.dxf.linetype.upper() not in ("BYLAYER",line_type) or
                abs(entity.dxf.ltscale-1)>1e-8 or entity.dxf.invisible):
            raise ValueError(f"{name} 实体 {entity.dxf.handle} 覆盖了工艺颜色、线型、比例或可见性。")
        counts[role] += 1
    return counts


def _run(args, working):
    run = subprocess.run(list(map(str, args)), cwd=working, capture_output=True, timeout=300)
    raw = run.stdout + run.stderr
    encoding = "utf-16-le" if raw[:500].count(b"\0") > 12 else "utf-8"
    if run.returncode:
        raise RuntimeError(f"{Path(args[0]).name} ({run.returncode}): " + raw.decode(encoding, "replace")[-700:])


def _convert(source, suffix, stage, acad, oda):
    stage.mkdir()
    if acad:
        src = stage / ("input" + source.suffix)
        shutil.copyfile(source, src)
        target = stage / ("out" + suffix)
        action = '(command "_.SAVEAS" "_2018" "out.dwg")' if suffix == ".dwg" else '(command "_.DXFOUT" "out.dxf" "16")'
        script = stage / "convert.scr"
        script.write_text('(setvar "FILEDIA" 0)\n(setvar "CMDECHO" 0)\n' + action +
                          '\n(command "_.QUIT")\n', encoding="ascii")
        _run([acad, "/i", src, "/s", script], stage)
    elif oda:
        inputs, outputs = stage / "input", stage / "output"
        inputs.mkdir(); outputs.mkdir()
        shutil.copyfile(source, inputs / ("drawing" + source.suffix))
        _run([oda, inputs, outputs, "ACAD2018", suffix[1:].upper(), "0", "1", "*"+source.suffix], stage)
        target = outputs / ("drawing" + suffix)
    else:
        raise ValueError("DWG 需要可用的 AutoCAD Core Console 或 ODA File Converter；也可指定 .dxf 作为交付格式。")
    if not target.is_file() or target.stat().st_size < 128:
        raise ValueError("转换器未生成 " + suffix)
    return target


def _text_style(doc, name):
    style = doc.styles.get(name)
    family, italic, bold = style.get_extended_font_data()
    ext = style.get_xdata("ACAD") if style.has_xdata("ACAD") else ()
    flags = next((tag.value for tag in ext if tag.code == 1071), None)
    font_file = Path(style.dxf.font).name.casefold()
    # AutoCAD may serialize the SimSun face of simsun.ttc as SimSun.ttf.
    if family in ("宋体", "SimSun") and font_file in ("simsun.ttc", "simsun.ttf"):
        font_file = "simsun"
        family = "SimSun"
    return name.upper(), round(style.dxf.width, 5), family, italic, bold, font_file, flags


def displayed_dimension(doc, dimension):
    """Read the actual anonymous block, including the filled arrow inserts."""
    leaves = []

    def walk(items, parent_layer, parent_color, stack):
        for item in items:
            kind = item.dxftype()
            if kind == "POINT":
                continue
            layer = item.dxf.layer if item.dxf.layer != "0" else parent_layer
            table = doc.layers.get(layer)
            color = item.dxf.color
            if item.dxf.hasattr("true_color") or (color == 256 and table.dxf.hasattr("true_color")):
                raise ValueError("尺寸图块检测到固定 RGB 色，请核对红色笔与 ACI 7 文字。")
            if color == 0:
                color = parent_color
            elif color == 256:
                color = abs(table.dxf.color)
            if kind == "INSERT":
                name = item.dxf.name
                if name in stack:
                    raise ValueError("尺寸箭头块存在循环参照。")
                walk(doc.blocks[name], layer, color, stack | {name})
            else:
                is_text = kind in ("TEXT", "MTEXT")
                if color != (7 if is_text else 1):
                    raise ValueError(f"尺寸块内 {kind} 的实际笔色 ACI {color} 不正确。")
                content = ""
                position = ()
                lettering = ()
                if is_text:
                    content = item.plain_text()
                    anchor = item.get_placement()[1] if kind == "TEXT" else item.dxf.insert
                    position = tuple(round(float(v), 5) for v in anchor)
                    height = item.dxf.height if kind == "TEXT" else item.dxf.char_height
                    lettering = (round(height, 5), _text_style(doc, item.dxf.style))
                leaves.append((kind, color, content, position, lettering))

    block = dimension.get_geometry_block()
    if block is None:
        raise ValueError("尺寸缺少可显示的图块。")
    walk(block, dimension.dxf.layer, dimension.dxf.color, set())
    if not any(kind in ("TEXT", "MTEXT") and label for kind, _, label, _, _ in leaves):
        raise ValueError("尺寸图块内没有可见的数值。")
    return tuple(sorted(leaves))


def _signature(path, *, with_paper=False):
    import ezdxf

    doc = ezdxf.readfile(path)
    if doc.units != 4 or doc.audit().errors:
        raise ValueError("回读需要毫米单位和有效的 DXF 结构。")
    check_process_styles(doc)
    def vec(point):
        return tuple(round(float(v), 5) for v in point)
    data = Counter()
    logo = logo_signature(doc)
    for ent in doc.modelspace():
        kind, d = ent.dxftype(), ent.dxf
        layer = doc.layers.get(d.layer)
        color = d.get("color", 256)
        line_type = d.get("linetype","BYLAYER")
        if line_type.upper() == "BYLAYER":
            line_type = layer.dxf.linetype
        base = (kind, d.layer, color if color != 256 else abs(layer.dxf.color), line_type.upper())
        if kind == "LINE":
            spec = (vec(d.start), vec(d.end))
        elif kind in ("ARC", "CIRCLE"):
            spec = (vec(d.center), round(d.radius,5), vec(d.extrusion))
            if kind == "ARC": spec += (round(d.start_angle % 360,5), round(d.end_angle % 360,5))
        elif kind == "ELLIPSE":
            spec = (vec(d.center),vec(d.major_axis),vec(d.extrusion),round(d.ratio,7),round(d.start_param,6),round(d.end_param,6))
        elif kind == "DIMENSION":
            raw = ent.get_measurement()
            style = ent.override()
            spec = (d.dimtype & 7, round(float(raw),5), (d.get("text","") or "<>"), displayed_dimension(doc, ent),
                    tuple(style.get(k) for k in ("dimclrd","dimclre","dimclrt")),
                    tuple((k, vec(d.get(k))) for k in ("defpoint","defpoint2","defpoint3","defpoint4","text_midpoint") if d.get(k) is not None))
        elif kind in ("TEXT","ATTDEF"):
            # Group 10 is a calculated left insertion position on justified TEXT.
            # CAD font metrics may change it when reopening. Compare its controlling
            # justification point (group 11), both points on FIT/ALIGNED text.
            alignment, point, end = ent.get_placement()
            spec = (alignment.name, vec(point), vec(end) if end is not None else (), ent.plain_text(), _text_style(doc, d.style),
                    round(d.height,5), round(d.rotation % 360,5), d.get("tag","") if kind=="ATTDEF" else "")
        elif kind == "MTEXT":
            spec = (vec(d.insert), ent.plain_text(), round(d.char_height,5), d.attachment_point,
                    _text_style(doc, d.style), round(d.width or 0.,5), round(d.line_spacing_factor,5),
                    d.line_spacing_style, vec(ent.get_text_direction().normalize()))
        elif kind == "SPLINE":
            spec = (d.degree,tuple(vec(p) for p in ent.control_points),tuple(vec(p) for p in ent.fit_points),
                    tuple(round(float(k),8) for k in ent.knots),tuple(round(float(w),8) for w in ent.weights))
        elif kind == "INSERT":
            spec = (d.name,vec(d.insert),tuple((a.dxf.tag,a.dxf.text) for a in ent.attribs))
            if d.name == BLOCK_NAME:
                spec += (vec((d.xscale,d.yscale,d.zscale)),round(d.rotation%360,5),vec(d.extrusion),logo)
        else:
            raise ValueError(f"新增图元 {kind} 需要扩展 DWG 回读校验。")
        data[base + (spec,)] += 1
    if with_paper:
        from sheet_layouts import paper_layout_signature
        return data, paper_layout_signature(doc)
    return data


def _registered_core_console():
    if os.name != "nt":
        return None
    import winreg

    try:
        clsid = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, r"AutoCAD.Application\CLSID")
        server = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\LocalServer32")
    except OSError:
        return None
    # Registered LocalServer32 may be unquoted even when its path contains spaces.
    match = re.match(r'^\s*"?(.+?\\acad\.exe)"?(?:\s|$)', os.path.expandvars(server), re.IGNORECASE)
    if match:
        console = Path(match[1]).with_name("accoreconsole.exe")
        if console.is_absolute() and console.is_file():
            return str(console)
    return None


def _converter_path(value):
    if not value:
        return None
    executable = os.path.expandvars(os.path.expanduser(str(value).strip().strip('"')))
    found = shutil.which(executable)
    return str(Path(found).resolve()) if found else None


def installed_converters(acad=None, oda=None):
    if acad and oda:
        raise ValueError("请选择一个 DWG 转换器。")
    if acad or oda:
        path = _converter_path(acad or oda)
        if not path:
            raise ValueError(f"找不到指定的 DWG 转换程序：{acad or oda}")
        return (path, None) if acad else (None, path)

    acad = _converter_path(os.getenv("ACCORECONSOLE")) or _converter_path("accoreconsole")
    oda = _converter_path(os.getenv("ODA_FILE_CONVERTER")) or _converter_path("ODAFileConverter")
    if acad or oda:
        return acad, oda
    acad = _registered_core_console()
    if not acad and os.name == "nt" and os.environ.get("ProgramFiles"):
        root = Path(os.environ["ProgramFiles"])
        for vendor in ("ODA", "Open Design Alliance"):
            candidates = sorted((root/vendor).glob("ODAFileConverter*/ODAFileConverter.exe"), reverse=True)
            oda = next((str(path) for path in candidates if path.is_file()), None)
            if oda:
                break
    return acad, oda


def write_dwg(dxf, dwg, acad=None, oda=None):
    acad, oda = installed_converters(acad, oda)
    dwg = Path(dwg)
    if dwg.exists(): raise FileExistsError(dwg)
    with tempfile.TemporaryDirectory() as temp:
        folder=Path(temp)
        native = _convert(Path(dxf), ".dwg", folder/"write", acad, oda)
        if not native.read_bytes()[:6].startswith(b"AC10"): raise ValueError("DWG 文件头无效。")
        readback = _convert(native, ".dxf", folder/"read", acad, oda)
        before, original_layouts = _signature(dxf, with_paper=True)
        after, saved_layouts = _signature(readback, with_paper=True)
        if before != after:
            raise ValueError("DWG 回读图元不符：" + str(list((before-after).items())[:2]) + " / " + str(list((after-before).items())[:2]))
        if original_layouts != saved_layouts:
            raise ValueError("DWG 回读时分件打印布局的纸张、视口或纸面注记发生变化。")
        with native.open("rb") as src, dwg.open("xb") as dest:
            shutil.copyfileobj(src,dest)
    return {"checked_entities": sum(after.values()), "checked_layouts":len(saved_layouts),
            "unit":"mm", "roundtrip":"DWG→DXF"}
