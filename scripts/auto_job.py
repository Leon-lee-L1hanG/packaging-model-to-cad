"""Prepare a packaging review drawing from the attachment's own assembly and geometry."""
from argparse import Namespace
from collections import defaultdict
from itertools import count
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import cadquery as cq

from auto_carton import carton_groups, carton_row
from auto_pallet import pallet_groups
from model_geometry import CannotFlatten, constant_profile, discrepancy
from packing_context import classify_surrounding, _CONTACT_MM, _intersects_boxes
from part_categories import _leaf_role, _PRODUCT_GROUP, _GENERIC_LEAF, _FORMED_CARTON, _packaging_divider, part_category
from step_inventory import digest, read_solids


_HANDLE = re.compile(r"(?:手[提挽拎]扣|提手扣|搬运提手|提手组件|carry(?:ing)? handle|hand(?:le|grip))"
                     r"(?:总成|装配|组件|外壳|壳体|扣体| assembly| housing)?[ _.-]*\d*$", re.I)
_STOCK = re.compile(r"蜂窝(?:纸板|板)|瓦楞纸板|珍珠[棉绵]|泡棉|胶合板|\b(?:EPE|EVA|corrugated board|honeycomb board|plywood)\b", re.I)


def leaf_class(row):
    name = row.get("source_product_name", "")
    paths = row.get("source_assembly_paths", [])
    ancestors = [n for path in paths for n in path]
    if any(_PRODUCT_GROUP.fullmatch(n.strip()) for n in ancestors) or _leaf_role(name) == "product":
        return "product"
    if any(_HANDLE.search(n) for n in [name, *ancestors]):
        return "hardware"
    return _leaf_role(name) or ("packaging" if _packaging_divider(name, paths) else "unknown")


def profile_or_views(solid, name):
    if _FORMED_CARTON.search(name):
        return {"method": "views", "formed_review_only": True,
                "notes": "成型视图。模型未给出本件经核对的平展。"}
    try:
        _, profile = constant_profile(solid, {})
    except CannotFlatten:
        return {"method": "views", "formed_review_only": True}
    normal = cq.Vector(*profile["profile_normal"])
    upright = cq.Vector(0, 0, 1)
    if abs(normal.z) > .9999:
        normal = normal if normal.z > 0 else -normal
        axis = cq.Vector(1, 0, 0)
        axis = (axis - normal * normal.dot(axis)).normalized()
    else:
        axis = upright.cross(normal).normalized()
        if max(axis.toTuple(), key=abs) < 0:
            axis, normal = -axis, -normal
    return {"method": "profile", "profile_normal": list(normal.toTuple()),
            "profile_x_axis": list(axis.toTuple()), "thickness_mm": profile["thickness_mm"]}


def repeated_dividers(solids, rows, names, paths, boards, unknown):
    """An unnamed instance needs both an identical body and a shared physical locator."""
    dividers = [j for j in sorted(boards) if re.search(r"刀卡|\bdivider\b", names[j], re.I)]
    matches = {}
    if not dividers:
        return matches

    def touches(i, j):
        return (_intersects_boxes(rows[i]["bbox_mm"], rows[j]["bbox_mm"], _CONTACT_MM)
                and solids[i-1].distance(solids[j-1]) <= _CONTACT_MM)

    for i in sorted(unknown):
        if (names[i] and not _GENERIC_LEAF.fullmatch(names[i])) or len(paths[i]) != 1 or not paths[i][0]:
            continue
        located = {}
        for j in dividers:
            if paths[i] != paths[j]:
                continue
            first, other = solids[j-1], solids[i-1]
            limit = max(1e-5, first.Volume()*1e-9)
            if abs(first.Volume()-other.Volume()) > limit:
                continue
            anchors = sorted(k for k in boards-{j} if paths[k]==paths[i] and touches(i,k) and touches(j,k))
            if anchors and discrepancy(first, other.translate(first.Center()-other.Center())) <= limit:
                located[j] = anchors
        if located and len({names[j] for j in located}) == 1:
            j = next(iter(located))
            matches[i] = (j, f"实体 {i} 与同一装配的具名刀卡 {j} 平移后完整实体双向差为零，"
                             f"且二者均接触定位包装件 {located[j]}。")
    return matches


def make_job(step, inventory, flat_for):
    if digest(step) != inventory["step_sha256"]:
        raise ValueError("源模型与本次自动清单的指纹不一致。")
    solids = [cq.Solid(body) for body in read_solids(step, [])]
    rows = {r["solid_index"]: r for r in inventory["solids"]}
    if set(rows) != set(range(1, len(solids) + 1)):
        raise ValueError("自动清单与源模型实体不对应。")
    names = {i: r.get("source_product_name", "") for i, r in rows.items()}
    paths = {i: r.get("source_assembly_paths", []) for i, r in rows.items()}
    roles = {i: leaf_class(r) for i, r in rows.items()}
    products = {i for i in rows if roles[i] == "product"}
    hardware = {i for i in rows if roles[i] == "hardware"}
    taken = products | hardware
    parts = []
    carton_ids = set()
    for family, indices in carton_groups(names, paths).items():
        if taken.intersection(indices):
            continue
        flat = flat_for(family)
        part = carton_row(family, indices, names, solids, flat)
        if part["method"] == "views":
            part["formed_review_only"] = True
        parts.append(part)
        taken.update(indices)
        carton_ids.update(indices)
    sleeve_parents = defaultdict(list)
    for part in parts:
        if part.get("part_type")=="sleeve" and len(part["solid_indices"])==3 and part["method"]=="native_carton":
            branch = part["name"]
            parents = {tuple(path[:path.index(branch)]) for i in part["solid_indices"] for path in paths[i] if branch in path}
            if len(parents)==1:
                sleeve_parents[parents.pop()].append(part)
    for pair in sleeve_parents.values():
        if len(pair)==2:
            first, second = pair
            first["paired_sleeve_solids"] = second["solid_indices"]
            second["paired_sleeve_solids"] = first["solid_indices"]
    for pallet in pallet_groups(solids, inventory, taken):
        parts.append(pallet)
        taken.update(pallet["solid_indices"])
    boards = {i for i in rows if i not in taken and roles[i] == "packaging"}
    repeats = repeated_dividers(solids, rows, names, paths, boards, rows.keys()-taken-boards)
    boards.update(repeats)
    context = classify_surrounding(solids, inventory, product_ids=products, carton_ids=carton_ids,
                                   packaging_ids=boards, hardware_ids=hardware)
    groups = defaultdict(list)
    for i in sorted(boards | context["inserts"].keys()):
        inferred = context["inserts"].get(i)
        name = inferred["name"] if inferred else names[repeats[i][0] if i in repeats else i]
        stock = None if inferred else _STOCK.search(name)
        material = stock.group(0) if stock else ""
        basis = (inferred["basis"] if inferred else repeats[i][1] if i in repeats
                 else "STEP 实体原名及装配路径指向包装分件。")
        notes = context["notes"].get(i, [])
        # Identical names or bounding boxes alone do not establish interchangeable parts.
        scope = [tuple(p) for p in paths[i]]
        if part_category({"name":name,"material":material})=="epe":
            # A mounting location can differ for the same manufactured part.
            # Preserve any qualified assembly/material names on the path.
            mount = r"(?:前|后|左|右|上|下)(?:端|侧)?(?:支点|支承位|安装位|定位点)"
            scope = [p[:-1] if len(p)>1 and re.fullmatch(mount,p[-1]) else p for p in scope]
        key = (name, material, tuple(notes), tuple(scope))
        for part in groups[key]:
            first = solids[part["solid_indices"][0]-1]
            other = solids[i-1]
            limit = max(1e-5, first.Volume()*1e-9)
            if abs(first.Volume()-other.Volume()) > limit:
                continue
            translated = discrepancy(first, other.translate(first.Center()-other.Center())) <= limit
            if not translated:
                if part_category(part) != "epe":
                    continue
                from native_carton import rigid_match
                try:
                    rigid_match(first, other)
                except ValueError:
                    continue
                part["representative_rigid_match"] = True
                part.pop("representative_rotations_z_deg", None)
            part["solid_indices"].append(i)
            if i in repeats:
                part["selection_basis"] += basis
            if part.get("representative_rigid_match"):
                part["group_basis"] = "同装配、品名、材料和备注，各珍珠棉实例经刚体旋转及平移后完整实体一致。"
            else:
                part["group_basis"] = "同一装配路径、品名、材料和备注，平移后完整实体的双向差集为零。"
                if part["method"] == "views":
                    part["representative_rotations_z_deg"] = [0]*len(part["solid_indices"])
            break
        else:
            part = dict(name=name, role="packaging", material=material, solid_indices=[i],
                        selection_basis=basis,
                        **profile_or_views(solids[i-1], name))
            if notes:
                part["notes"] = notes
                part["machine_hold_reasons"] = list(notes)
            groups[key].append(part)
            parts.append(part)
        taken.add(i)
    for group, indices, label, reason in (
            ("product", products, "被包装产品", "原生产品名称或所属的产品装配节点。"),
            ("reference", hardware, "原生手挽扣配件", "原生实体或父零件为扣件。仅记录已有安装位置，孔线以板件本身为准。"),
            ("unknown", rows.keys()-taken, "用途证据不足", "缺少可区分包装与产品的装配或几何证据，未进入加工图。")):
        if indices:
            parts.append(dict(name=label, role=group, solid_indices=sorted(indices), selection_basis=reason))
    for index, part in enumerate(parts, 1):
        part["id"] = f"P{index}"
        if part["role"] == "packaging":
            part["model_review"] = True
    return {"step_sha256": inventory["step_sha256"], "parts": parts,
            "reference_exclusions": {str(r["reference_index"]): f"独立 {r['topology']} 拓扑，无可下料的闭合实体。"
                                     for r in inventory.get("reference_shapes", [])}}


def auto_draw(args):
    from draw import build, prepare_attachment, run_caxa_export, write_json
    source = args.source.resolve(strict=True)
    output = args.output.absolute()
    if output.suffix.lower() not in (".dwg", ".dxf"):
        raise ValueError("请选择 DWG 或 DXF 成果文件名。")
    output.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=output.stem+"-sources-", dir=output.parent))
    info = prepare_attachment(source, work)
    step = Path(info["step"])
    supplied = args.flat.resolve(strict=True) if args.flat else None
    flat_warnings = []
    flat_numbers = count(1)
    def flat_for(family):
        if supplied or source.suffix.lower() != ".ics":
            return supplied
        dest = work / f"flat-{next(flat_numbers)}"
        dest.mkdir()
        copy = dest/"inspection.ics"
        flat = dest/"flat.stp"
        try:
            shutil.copyfile(source, copy)
            if digest(copy) != info["source_sha256"]:
                raise ValueError("平展用的副本与原模型指纹不同。")
            run_caxa_export(copy, flat, dest/"ExportScene.exe", carton=family)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            flat_warnings.append(f"{family} 无法导出原生平展，仅可作成型核对：{error}")
            return None
        return flat
    job = make_job(step, info, flat_for)
    job_path = work / "job.json"
    write_json(job_path, job)
    evidence = dict(job=str(job_path), step=str(step), inventory=info["inventory"],
                    source_sha256=info["source_sha256"], warnings=flat_warnings)
    if digest(source) != info["source_sha256"]:
        raise ValueError("源附件在自动选件期间已变化。")
    if not any(p["role"] == "packaging" for p in job["parts"]):
        return dict(status="no_packaging", **evidence, drawing=None,
                    reason="模型中没有证据充分的包装件。可在自动清单中查看原生归属和排除结果。")
    result = build(Namespace(step=step, job=job_path, output=output, acad=args.acad, oda=args.oda,
                             machine_paths=None), versioned=True)
    return dict(status="review", **evidence, **result)
