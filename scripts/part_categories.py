"""Classify a manufacturing sheet from its job fields or a legacy parts note."""
import re


def part_category(spec):
    """Return the sheet group. Other packaging shares the carton row."""
    declared = spec.get("part_category")
    if declared is not None:
        if declared not in ("carton", "pallet", "epe"):
            raise ValueError("part_category 须为 carton、pallet 或 epe。")
        return declared
    name = str(spec.get("name") or "").casefold().strip()
    material = str(spec.get("material") or "").casefold()
    # Use the name of the unit being drawn. A pallet carton or pallet corner
    # protector is a separate product from a complete pallet.
    pallet_noun = r"(?:栈板|棧板|木卡板|木托盘|木製托盤|木托盤|\bpallet)"
    suffix = r"(?:\s*(?:总成|組合|组合|组件|总装|assembly))?(?:\s*[-_]?\s*[a-z]?\d+|\s*\([^()]*\)|\s*（[^（）]*）)?$"
    if re.search(pallet_noun + suffix, name) or (
        re.fullmatch(r"(?:托盘|托盤|卡板)" + suffix, name) and re.search(r"木|wood|plywood", material)
    ):
        return "pallet"
    epe = r"珍珠[棉绵綿]|发泡聚乙烯|發泡聚乙烯|expanded\s+polyethylene|(?<![a-z])epe(?![a-z])"
    material = re.sub(r"(?:非|不含|not\s+|non[ -]?)\s*(?:" + epe + ")", "", material)
    if re.search(epe, name) or re.search(epe, material):
        return "epe"
    return "carton"


def category_from_note(text):
    # Legacy sheet reports only kept an ID. Read the item/material fields of
    # the associated editable note, excluding mentions in process remarks.
    fields = dict(re.findall(r"^(品名|材质|材料)[：:][ \t]*([^\r\n]*)", text, re.MULTILINE))
    return part_category({"name": fields.get("品名"), "material": fields.get("材质") or fields.get("材料")})
