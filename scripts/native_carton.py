"""Read a carton's own flat-state panels, retaining their measured cut edges and hinge axes."""
from collections import Counter, defaultdict
import math
from pathlib import Path
import re
from unicodedata import normalize

import cadquery as cq
import ezdxf

from step_inventory import digest, read_solids


TOL = 1e-5  # mm
FEFCO = re.compile(r"\bfefco[ -]*(\d{4})\b",re.I)
SLEEVE = re.compile(r"围框|圍框|\b(?:corrugated|carton) sleeve\b",re.I)


def named_carton_body(name):
    name = normalize("NFKC", str(name or "")).casefold().strip()
    name = re.sub(r"\s*\([^()]*\)\s*$", "", name)
    return bool(re.search(r"(?:半[页頁翼](?:式|纸|紙)?箱|半[摇搖][盖蓋]箱|半[开開]槽箱|\bhalf[- ]slotted (?:case|carton|box))"
                          r"(?:箱体|箱體|本体|本體|成型)?(?:\s*[-_]?\d+)?$", name))


def check_tree_selection(spec, paths, states, expected_family=None):
    method=spec.get("method")
    name=re.sub(r"\s*[（(][^）()]*[）)]\s*$","",str(spec.get("name") or "")).strip()
    fefco_name = re.fullmatch(r"fefco[ -]*\d{4}(?:\s+[a-z]+[- ]flute)?",name,re.I)
    if method!="native_carton" and not (fefco_name or named_carton_body(name) or re.search(r"(?:箱|箱体|箱體|carton|box)$",name,re.I)):
        return None
    indices=set(spec["solid_indices"])
    branches=defaultdict(set)
    for i, alternatives in paths.items():
        for path in alternatives:
            for k,ancestor in enumerate(path[:-1]):
                if ((FEFCO.search(ancestor) or SLEEVE.search(ancestor)) and path[k+1].casefold() in
                        {"closed","cerrado","成型","闭合","plano","flat","unfolded","平展","opened","abierto"}):
                    branches[tuple(path[:k+2])].add(i)
    matched=[(branch,parts) for branch,parts in branches.items() if indices & parts]
    if not matched and expected_family is None:
        return None
    if len(matched)!=1 or matched[0][1]!=indices:
        raise ValueError("须选择同一箱体或围框状态子树内的全部板件；单独生产的板件请按实际品名出图。")
    branch,_=matched[0]
    family=branch[-2].casefold()
    if method=="native_carton" and (branch[-1].casefold() not in states or (expected_family and expected_family!=family)):
        raise ValueError("所选实体的 FEFCO 箱型或 Closed/Plano 状态与本次出图不符。")
    if method in ("cap","sleeve","profile"):
        raise ValueError("整套 FEFCO 箱体不能用单块板件、围框或四槽盖代替，须核对平展或使用成型视图。")
    return family


def checked_input(job_dir, process, key, suffixes):
    filename = process.get(key)
    checksum = process.get(key + "_sha256")
    if not isinstance(filename, str) or not filename.strip() or not isinstance(checksum, str):
        raise ValueError(f"请提供 {key} 的文件路径及 {key}_sha256。")
    path = (Path(job_dir) / filename).resolve()
    if path.suffix.lower() not in suffixes or not path.is_file() or digest(path) != checksum.lower():
        raise ValueError(f"{key} 的文件、格式或 SHA-256 不符，请核对本单版次。")
    return path


def poses(shape, area, length):
    center = shape.Center()
    for face in shape.Faces():
        if face.geomType() != "PLANE" or not math.isclose(face.Area(), area, abs_tol=TOL, rel_tol=1e-8):
            continue
        for edge in face.outerWire().Edges():
            if edge.geomType() == "LINE" and math.isclose(edge.Length(), length, abs_tol=TOL, rel_tol=1e-8):
                direction = (edge.endPoint()-edge.startPoint()).normalized()
                for x_dir in (direction, -direction):
                    yield cq.Plane(center, xDir=x_dir, normal=face.normalAt()).toLocalCoords(shape)


def rigid_match(folded, flat):
    from model_geometry import discrepancy
    volume = folded.Volume()
    limit = max(1e-5, volume*1e-8)
    if abs(volume-flat.Volume()) <= limit and flat.isValid():
        faces = [f for f in folded.Faces() if f.geomType()=="PLANE"]
        if faces:
            face = max(faces,key=lambda f:f.Area())
            edges = [e for e in face.outerWire().Edges() if e.geomType()=="LINE"]
            if edges:
                area, length = face.Area(), max(e.Length() for e in edges)
                original = next(poses(folded,area,length))
                for candidate in poses(flat,area,length):
                    residual = discrepancy(original,candidate)
                    if residual <= limit:
                        return residual
    raise ValueError("平展板与对应成型板经刚体对准后实体不一致，请核对平展态、实体对应和模型版次。")


def hinge_spans(local, zmid, thickness):
    axes = defaultdict(list)
    for i, shape in enumerate(local):
        for face in shape.Faces():
            if face.geomType() != "CYLINDER":
                continue
            cylinder = face._geomAdaptor().Cylinder()
            direction = cylinder.Axis().Direction()
            center = cylinder.Location()
            if abs(direction.Z()) > 1e-7 or abs(center.Z()-zmid) > TOL or abs(cylinder.Radius()-thickness/2) > TOL:
                continue
            bounds = face.BoundingBox()
            if abs(direction.X()) > 1-1e-8:
                key = ("x", round(center.Y(),5))
                span = bounds.xmin, bounds.xmax
            elif abs(direction.Y()) > 1-1e-8:
                key = ("y", round(center.X(),5))
                span = bounds.ymin, bounds.ymax
            else:
                raise ValueError("平展板铰轴不平行给定的二维坐标轴，请核对 flat_x_axis 或另取刀版。")
            axes[key].append((i, span))
    folds = []
    links = set()
    for (direction, k), spans in axes.items():
        for pos, (i, (a,b)) in enumerate(spans):
            for j,(c,d) in spans[pos+1:]:
                lo,hi = max(a,c),min(b,d)
                if i == j or hi-lo <= TOL:
                    continue
                pair = tuple(sorted((i,j)))
                if pair in links:
                    raise ValueError("同一对板的轴线分段不唯一，请核对真实刀压版。")
                links.add(pair)
                line = ((lo,k),(hi,k)) if direction=="x" else ((k,lo),(k,hi))
                folds.append(line)
    # One blank: every panel must be reached via a real shared hinge.
    reached = {0}
    for _ in range(len(local)-1):
        for i,j in links:
            if i in reached or j in reached:
                reached.update((i,j))
    if len(reached)!=len(local) or len(links)!=len(local)-1:
        raise ValueError("平展板未形成一张连通且可核对的铰接刀版，不能自动用相邻边代替折位。")
    return folds


def draw_native_carton(drawing, spec, folded, layers, job_dir, family):
    from model_geometry import source_note, unit_vector, write_profile
    process = spec.get("process")
    if not isinstance(process,dict) or not source_note(process.get("basis")):
        raise ValueError("native_carton 需记录本单成型件、平展态和板件对应的来源 process.basis。")
    flat_path = checked_input(job_dir,process,"flat_step",{".step",".stp"})
    indices = process.get("flat_indices")
    paths={}
    all_flat = read_solids(flat_path, [], assembly_paths=paths)
    if not isinstance(indices,list) or len(indices)!=len(folded) or len(indices)<2 or any(
            type(i) is not int or not 1<=i<=len(all_flat) for i in indices) or len(set(indices))!=len(indices):
        raise ValueError("flat_indices 须逐项对应当前箱体的成型板件，且不重复。")
    check_tree_selection({**spec,"solid_indices":indices},paths,{"plano","flat","unfolded","平展"},family)
    flat = [cq.Solid(all_flat[i-1]) for i in indices]
    residuals = [rigid_match(a,b) for a,b in zip(folded,flat)]
    normal = unit_vector(process.get("flat_normal"),"flat_normal")
    x_dir = unit_vector(process.get("flat_x_axis"),"flat_x_axis")
    if abs(normal.dot(x_dir))>1e-7:
        raise ValueError("flat_normal 与 flat_x_axis 须正交。")
    plane = cq.Plane(flat[0].Center(),xDir=x_dir,normal=normal)
    local = [plane.toLocalCoords(s) for s in flat]
    boxes = [s.BoundingBox() for s in local]
    first = boxes[0]
    if min(first.zlen, first.xlen, first.ylen)<=TOL or any(max(abs(b.zmin-first.zmin),abs(b.zmax-first.zmax))>TOL for b in boxes):
        raise ValueError("所选板件未在同一厚度和平面内，请取原模型的有效平展态。")
    zmid = (first.zmin+first.zmax)/2
    bounds = cq.Compound.makeCompound(local).BoundingBox()
    mid = ((bounds.xmin+bounds.xmax)/2,(bounds.ymin+bounds.ymax)/2,zmid)
    cutter = cq.Face.makeFromWires(cq.Workplane("XY",origin=mid).rect(bounds.xlen+2,bounds.ylen+2).val())
    sections = [shape.intersect(cutter).Faces() for shape in local]
    if any(len(f)!=1 for f in sections):
        raise ValueError("有板件无法取得唯一的材料中面，请核对平展实物。")
    united = sections[0][0].fuse(*(s[0] for s in sections[1:])).clean().Faces()
    if len(united)!=1 or not united[0].isValid():
        raise ValueError("平展中面未构成单一有效的下料轮廓。")
    face = united[0]
    folds = hinge_spans(local,zmid,first.zlen)
    if digest(flat_path)!=process["flat_step_sha256"].lower():
        raise ValueError("平展 STEP 在读取期间已变更。")
    records = [(face,folds)]
    metadata = {}
    check_reference = process.get("confirmed") is True and (not spec.get("_trial_only") or bool(process.get("dieline_dxf")))
    if "_production_profile" in spec and not check_reference:
        from production_native import reshape_native
        from OCP.StdFail import StdFail_NotDone
        from OCP.Standard import Standard_Failure, Standard_ConstructionError, Standard_DomainError
        try:
            records, sizes = reshape_native(face,folds,[s[0] for s in sections],folded,spec,family,first.zlen)
        except ValueError as exc:
            metadata.update(production_status="review",production_reason=str(exc))
        except (RuntimeError, StdFail_NotDone, Standard_Failure, Standard_ConstructionError, Standard_DomainError):
            metadata.update(production_status="review",production_reason="按工艺尺寸重建原生边界失败，需核对本件生产刀线。")
        else:
            if sizes["status"]=="review":
                metadata.update(production_status="review",production_reason=sizes["reason"],tail_rounding=sizes["tail_rounding"])
            else:
                metadata.update(production_status="calculated",production_reason="",
                                production_mm=sizes["production_mm"],applied_inner_mm=sizes["inner_mm"])
                if "flap_basis" in sizes:
                    metadata["flap_basis"] = sizes["flap_basis"]
    reports = []
    for page,(profile,creases) in enumerate(records):
        from production_native import native_slots
        profile,creases,slots = native_slots(profile,creases,spec,family,verified=check_reference)
        target = drawing
        if page:
            from cadquery.occ_impl.exporters.dxf import DxfDocument
            target = DxfDocument()
            for key in ("CUT","FOLD"):
                target.add_layer(layers[key],color=7 if key=="CUT" else 1)
        box = profile.BoundingBox()
        size = write_profile(target,profile,layers["CUT"])
        for a,b in creases:
            target.msp.add_line((a[0]-box.xmin,a[1]-box.ymin),(b[0]-box.xmin,b[1]-box.ymin),
                                dxfattribs={"layer":layers["FOLD"]})
        info = {"size_mm":size,"blank_size_mm":size,"pieces_per_instance":1,"holes":len(profile.innerWires()),
                "area_mm2":profile.Area(),"thickness_mm":first.zlen,"flat_step_sha256":process["flat_step_sha256"],
                "flat_indices":indices,"rigid_residuals_mm3":residuals,"hinges":len(creases),"template_confirmed":False,
                "process_basis":source_note(process["basis"]),"basis":"按同版平展逐板核对刚体几何，中面联合取刀线，成对铰轴取模型折位。",
                **metadata,**slots}
        if info.get("production_status")=="calculated":
            info.update(basis="按成型内外面实测及本机工艺绘各片生产刀边与压线，保留原槽口和各自的孔型。")
        if info.get("tail_rounding"):
            info.update(basis="按原生平展绘核对图，末片已有退让按半毫米调整凑整，生产尺寸待核。")
        if check_reference:
            verified = checked_input(job_dir,process,"dieline_dxf",{".dxf"})
            check_dieline(verified,target,layers)
            if digest(verified)!=process["dieline_dxf_sha256"].lower():
                raise ValueError("工艺刀版在读取期间已变更。")
            info.update(template_confirmed=True,dieline_dxf_sha256=digest(verified))
            if "_production_profile" in spec:
                info.update(production_status="verified_drawing",production_reason="")
        reports.append((target,info))
    primary=reports[0][1]
    if len(reports)>1:
        primary["_other_blanks"]=reports[1:]
    return primary


def check_dieline(path,drawing,layers):
    from machine_paths import _audit_style
    from drafting_linework import prepare_paths
    doc = ezdxf.readfile(path)
    audit = doc.audit()
    if doc.units!=4 or audit.errors or audit.fixes:
        raise ValueError("工艺刀版须为毫米制、结构有效的单件 CUT/FOLD DXF。")
    roles = {layers[k]:k for k in ("CUT","FOLD")}

    def signature(space, supplied):
        groups = defaultdict(list)
        for entity in space:
            role = entity.dxf.layer if supplied else roles.get(entity.dxf.layer)
            if role is None:
                continue
            if role not in ("CUT","FOLD") or entity.dxftype()!="LINE":
                raise ValueError("当前同版刀图校对入口仅支持由直线组成的单片 CUT/FOLD 刀版。")
            if supplied:
                _audit_style(doc,entity,role)
            if max(abs(entity.dxf.start.z),abs(entity.dxf.end.z))>TOL:
                raise ValueError("刀版实体不在 XY 平面。")
            groups[role].append(entity)
        if not all(groups[r] for r in ("CUT","FOLD")):
            raise ValueError("刀版缺少 CUT 或 FOLD 实体。")
        cuts = [p for e in groups["CUT"] for p in (e.dxf.start,e.dxf.end)]
        x0, y0 = min(p.x for p in cuts), min(p.y for p in cuts)
        def ends(a,b):
            return tuple(sorted((round(p.x-x0,5),round(p.y-y0,5)) for p in (a,b)))
        strokes,_,checks = prepare_paths(groups)
        if checks["overlapping_or_zero_length_segments_removed"]:
            raise ValueError("刀版含重线或零长线。")
        return (Counter((r,ends(a,b)) for r,a,b in strokes),
                Counter(ends(e.dxf.start,e.dxf.end) for e in groups["FOLD"]))

    if signature(doc.modelspace(),True) != signature(drawing.msp,False):
        raise ValueError("工艺刀版的刀边、槽底或压痕端点与本单原生平展不一致，请核对生产补偿。")
