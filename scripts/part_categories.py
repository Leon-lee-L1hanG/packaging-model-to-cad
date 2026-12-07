"""Classify a manufacturing sheet from its job fields or a legacy parts note."""
import re


# Read the noun being drawn: a product tray is packaging; the motor inside it is not.
# Ambiguous leaves (panel, bracket, a serial number) have no intrinsic role.
_CARTON_TYPES = r"[纸紙]箱|(?:半|全)[页頁翼]箱|全[叠疊]箱|[围圍]框|天地[盖蓋]|[天地][盖蓋]"
_FORMED_CARTON = re.compile(_CARTON_TYPES + r"|箱[体體]|[开開]槽箱|carton|sleeve", re.I)
_PACK_NAME = re.compile(
    _CARTON_TYPES + r"|箱片|纸盒|包装箱|平卡|刀卡|[纸紙]隔板|纸垫板|"
    r"纸板|蜂窝板|瓦楞|珍珠[棉绵綿]|泡棉|缓冲垫|内衬|端衬|衬垫|护角|护边|护垫|保护垫|产品托|"
    r"栈板|棧板|木托盘|纸托|运输托盘|纸护|手挽孔侧板|"
    r"\b(?:carton|corrugated|pallet|divider|dunnage|cushion|foam|epe|insert|liner|sleeve|packing tray|product tray)\b", re.I)
_PRODUCT_NAME = re.compile(
    r"被包(?:装)?(?:的)?(?:产品|设备|物)|产品|主机|整机|机柜|设备|电机|电控柜|"
    r"控制柜|门锁|侧门组|反应器|培养系统|包装机|成型机|"
    r"\b(?:product|payload|motor|controller|machine body|equipment|chassis)\b", re.I)
_PACK_MATERIAL = re.compile(r"瓦楞|纸板|蜂窝纸|泡棉|珍珠[棉绵綿]|发泡聚乙烯|\b(?:EPE|EVA|corrugated|foam|cardboard)\b",re.I)
_GENERIC_LEAF = re.compile(r"(?:open cascade step translator.*|(?:零件|部件|实体|设计|part|solid|body|shape|component|none|unnamed)[\s.()_\d-]*|[\d._-]+)", re.I)
_PRODUCT_GROUP = re.compile(r"(?:[产產]品|被包[装裝][产產]品|被包物|[产產]品本[体體]|主[机機]|整[机機]|[设設][备備](?:本[体體])?|product|payload|equipment)"
                            r"(?:[ _-]*(?:[总總]成|[总總][装裝]|[装裝]配(?:[体體])?|[组組]件|部件|assembly|components?))?[ _-]*\d*",re.I)
_PACKAGING_GROUP = re.compile(
    r"(?:包[装裝](?:件|分件|[组組]件|[装裝]配(?:[体體])?|[内內][衬襯])|[内內][衬襯](?:[组組]件)?|"
    r"(?:packaging|packing)(?:[ _-](?:assembly|components?|inserts?))?)[ _-]*\d*", re.I)


def _packaging_divider(name, paths):
    if not re.fullmatch(r"隔板(?:[ _.-]*\d+)?", name.strip()):
        return False
    return bool(paths) and all(any(_PACKAGING_GROUP.fullmatch(node.strip()) for node in path) for path in paths)


def _leaf_role(name):
    normalized = re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", name).replace("_"," ")
    package = list(_PACK_NAME.finditer(normalized))
    product = list(_PRODUCT_NAME.finditer(normalized))
    if product and (not package or product[-1].start() > package[-1].start()):
        return "product"
    return "packaging" if package else ""


def packaging_identity(spec, names, assembly_paths, excluded_products):
    """Return the evidence for selection or the reason to withhold this whole part."""
    indices = spec["solid_indices"]
    if excluded_products.intersection(indices):
        return False, "选件中包含本作业单已明确为被包产品的实体。"
    for i in indices:
        paths = assembly_paths.get(i, ())
        product_paths = [path for path in paths if any(_PRODUCT_GROUP.fullmatch(node.strip()) for node in path)]
        if product_paths:
            return False, f"实体 {i} 的原生装配路径指向被包产品：" + " / ".join(product_paths[0])
    source_roles = [("packaging" if _packaging_divider(names.get(i, ""), assembly_paths.get(i, ()))
                     else _leaf_role(names.get(i, ""))) for i in indices]
    name_role = _leaf_role(str(spec.get("name") or ""))
    if "product" in source_roles or name_role == "product":
        return False, "原生实体名或本单分件名称指向被包产品。请核对实体编号和装配用途。"
    if all(role == "packaging" for role in source_roles):
        return True, "已按实体编号核对 STEP 包装零件名。"
    basis = spec.get("selection_basis")
    if isinstance(basis,str) and basis.strip().casefold() not in ("","待核","待确认","未知","unknown","none"):
        return True, basis.strip()
    bom = spec.get("pallet_bom")
    if part_category(spec)=="pallet" and isinstance(bom,dict) and bom.get("rows") and bom.get("basis"):
        return True, "按本托的装配明细及构件对应关系核对。"
    # Older reviewed jobs may bind a named part to a packaging process/material or
    # grouped installation evidence, even when the exporter wrote placeholder names.
    method = spec.get("method")
    process = spec.get("process") or {}
    if method in ("sleeve","cap","native_carton") and isinstance(process,dict) and process.get("basis"):
        return True, "按经模型核对的箱型和本件加工依据选件。"
    spec_name = str(spec.get("name") or "")
    if any(names.get(i) and not role and not _GENERIC_LEAF.fullmatch(names[i]) and names[i] not in spec_name
           for i,role in zip(indices,source_roles)):
        return False, "STEP 原名未能证实该包装用途。请补充对应编号的 selection_basis。"
    named_part = name_role == "packaging" or re.search(r"垫片|垫板|隔板|挡板|侧板|开槽盖|箱体|底盖|底托",spec_name)
    if named_part and (_PACK_MATERIAL.search(str(spec.get("material") or "")) or
            (len(indices)>1 and str(spec.get("group_basis") or "").strip())):
        return True, "本单制造品名与包装用料或重复件装配依据相符。"
    return False, "包装身份依据不足。请核对装配树、包装明细或当前工单中对应实体的用途，并填写 selection_basis。"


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
