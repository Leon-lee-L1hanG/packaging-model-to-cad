"""Export one verified, local-coordinate cutting/creasing DXF per flat packaging part."""
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import cadquery as cq
import ezdxf
from ezdxf import zoom
from ezdxf.math import Vec3
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.Geom2d import Geom2d_BSplineCurve, Geom2d_Circle, Geom2d_Ellipse, Geom2d_Line, Geom2d_TrimmedCurve
from OCP.Geom2dAdaptor import Geom2dAdaptor_Curve
from OCP.Geom2dInt import Geom2dInt_GInter
from OCP.GeomAPI import GeomAPI
from OCP.TColgp import TColgp_Array1OfPnt2d
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
from OCP.TopAbs import TopAbs_IN, TopAbs_ON
from OCP.gp import gp_Ax2d, gp_Dir2d, gp_Pln, gp_Pnt2d

from model_geometry import source_note


TOL = 1e-6  # mm, endpoint topology and coplanarity
PROCESSES = {"CUT": (7, "CONTINUOUS"), "FOLD": (1, "CONTINUOUS")}


def _audit_style(doc, entity, role):
    d = entity.dxf
    layer = doc.layers.get(d.layer)
    aci, required_type = PROCESSES[role]
    index = d.color
    if (layer.is_off() or layer.is_frozen() or d.invisible or
            layer.dxf.color != aci or index not in (aci, 256) or
            d.hasattr("true_color") or layer.dxf.hasattr("true_color") or
            d.hasattr("color_name") or layer.dxf.hasattr("color_name")):
        raise ValueError(f"{d.layer} 含隐藏实体、非预期 ACI 或真彩色覆盖。")
    lt = d.linetype.upper()
    line_type = layer.dxf.linetype.upper() if lt == "BYLAYER" else lt
    if line_type != required_type or layer.dxf.linetype.upper() != required_type:
        raise ValueError(f"{d.layer} 的图层和实体须使用 {required_type} 实线。")
    if any(tag.code == 49 for tag in doc.linetypes.get(line_type).pattern_tags.tags):
        raise ValueError(f"{d.layer} 的连续实线不能包含划段间隔。")
    if not math.isclose(d.ltscale, 1.) or abs(d.get("thickness",0) if d.is_supported("thickness") else 0) > TOL:
        raise ValueError(f"{d.layer} 含异常线型比例或厚度。")


def _point(vec):
    vec = Vec3(vec)
    if not all(math.isfinite(v) for v in vec) or abs(vec.z) > TOL:
        raise ValueError("加工路径的坐标必须位于毫米 XY 平面。")
    return gp_Pnt2d(vec.x, vec.y)


def _array(array_type, values):
    values = list(values)
    array = array_type(1,len(values))
    for index, value in enumerate(values,1):
        array.SetValue(index,value)
    return array


def _native_curve(entity):
    kind = entity.dxftype()
    d = entity.dxf
    if kind == "LINE":
        p, q = _point(d.start), _point(d.end)
        distance = p.Distance(q)
        if distance <= TOL:
            raise ValueError("加工路径含零长度直线。")
        direction = gp_Dir2d(q.X()-p.X(), q.Y()-p.Y())
        return Geom2d_TrimmedCurve(Geom2d_Line(p,direction),0,distance)
    if kind in ("CIRCLE","ARC","ELLIPSE"):
        normal = d.extrusion.normalize()
        if abs(normal.x) > 1e-10 or abs(normal.y) > 1e-10:
            raise ValueError("加工圆弧/椭圆必须位于 XY 平面。")
        if kind == "ELLIPSE":
            center, axis = _point(d.center), d.major_axis
            _point(axis)
            basis = gp_Ax2d(center,gp_Dir2d(axis.x,axis.y))
            curve = Geom2d_Ellipse(basis,axis.magnitude,axis.magnitude*d.ratio,normal.z>0)
            start, end = d.start_param, d.end_param
            if abs(end-start) >= math.tau-1e-12:
                return curve
        else:
            ocs = entity.ocs()
            basis = gp_Ax2d(_point(ocs.to_wcs(d.center)),gp_Dir2d(ocs.ux.x,ocs.ux.y))
            curve = Geom2d_Circle(basis,d.radius,normal.z>0)
            if kind == "CIRCLE":
                return curve
            start, end = math.radians(d.start_angle), math.radians(d.end_angle)
        return Geom2d_TrimmedCurve(curve,start,start+(end-start)%math.tau)
    if kind == "SPLINE":
        # A fit-only spline does not explicitly encode the interpolation policy
        # of the receiving controller. Retain exact, defined NURBS only.
        if len(entity.control_points) == 0 or len(entity.knots) == 0:
            raise ValueError("机用样条需要明确的控制点与节点矢量，请从 CAD 导出控制点样条。")
        poles = _array(TColgp_Array1OfPnt2d,(_point(v) for v in entity.control_points))
        counts = Counter(entity.knots)
        if list(counts) != sorted(counts):
            raise ValueError("样条节点顺序无效。")
        args = [_array(TColStd_Array1OfReal,counts), _array(TColStd_Array1OfInteger,counts.values()),d.degree]
        if len(entity.weights):
            args.insert(0,_array(TColStd_Array1OfReal,entity.weights))
        # DXF periodic splines may use an expanded (nonperiodic) pole/knot
        # vector. Try its native representation, then the expanded one.
        try:
            return Geom2d_BSplineCurve(poles,*args,bool(d.flags & 2))
        except RuntimeError:
            if not d.flags & 2:
                raise
            return Geom2d_BSplineCurve(poles,*args,False)
    raise ValueError(f"加工层出现 {kind}；允许的路径实体为 LINE、ARC、CIRCLE、ELLIPSE 和明确定义的 SPLINE。")


@dataclass
class PathEdge:
    role: str
    curve: object
    shape: cq.Edge
    ends: list
    box: object


def _intersections(curve, other=None):
    adaptors = [Geom2dAdaptor_Curve(curve)]
    if other is not None:
        adaptors.append(Geom2dAdaptor_Curve(other))
    result = Geom2dInt_GInter(*adaptors,TOL/20,TOL/20)
    if not result.IsDone():
        raise ValueError("加工曲线相交判定未完成。")
    points = [result.Point(i).Value() for i in range(1,result.NbPoints()+1)]
    for i in range(1,result.NbSegments()+1):
        segment = result.Segment(i)
        if not segment.HasFirstPoint() or not segment.HasLastPoint():
            raise ValueError("加工路径存在共线或共曲线重叠。")
        a,b = segment.FirstPoint(),segment.LastPoint()
        # Compare along the original curve as well: a complete coincident
        # circle starts and ends at the same point.
        middle = curve.Value((a.ParamOnFirst()+b.ParamOnFirst())/2)
        if max(a.Value().Distance(b.Value()), a.Value().Distance(middle)) > TOL:
            raise ValueError("加工路径存在正长度重叠。")
        points.append(a.Value())
    return points


def _check_paths(entities, part):
    edges = []
    for role, e in entities:
        curve = _native_curve(e)
        start, end = curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())
        ends = [] if start.Distance(end) <= TOL else [start,end]
        shape = cq.Edge(BRepBuilderAPI_MakeEdge(GeomAPI.To3d_s(curve,gp_Pln())).Edge())
        if not shape.isValid() or shape.Length() <= TOL:
            raise ValueError("加工路径含无效边或零长度曲线。")
        if e.dxftype() == "SPLINE":
            for point in _intersections(curve):
                if ends or point.Distance(start)>TOL:
                    raise ValueError("加工样条存在自交。")
        edges.append(PathEdge(role,curve,shape,ends,shape.BoundingBox()))
    # Sweep by bounding box before exact curve intersection queries.
    ordered = sorted(edges,key=lambda e:e.box.xmin)
    for index, left in enumerate(ordered):
        for right in ordered[index+1:]:
            if right.box.xmin > left.box.xmax+TOL:
                break
            if right.box.ymin > left.box.ymax+TOL or left.box.ymin > right.box.ymax+TOL:
                continue
            for point in _intersections(left.curve,right.curve):
                ends = [any(point.Distance(p) <= TOL for p in edge.ends) for edge in (left,right)]
                if left.role != right.role:
                    # A crease may terminate on a continuous, unsplit arc.
                    permitted = ends[0] if left.role == "FOLD" else ends[1]
                else:
                    permitted = all(ends)
                if not permitted:
                    raise ValueError(f"{left.role}/{right.role} 路径存在中途穿越或异常接触。")
    cuts = [e for e in edges if e.role=="CUT"]
    folds = [e for e in edges if e.role=="FOLD"]
    if not cuts or (part["method"] in ("sleeve","cap","carton_blank","native_carton") and not folds):
        raise ValueError("缺少外轮廓或该展开所需的压痕实体。")
    endpoints = sorted((p for e in cuts for p in e.ends),key=lambda p:p.X())
    for i,p in enumerate(endpoints):
        # Count distinct incident ends without rounding onto grid boundaries.
        count = 1
        for step in (-1,1):
            j=i+step
            while 0<=j<len(endpoints) and abs(endpoints[j].X()-p.X())<=TOL:
                count += int(endpoints[j].Distance(p)<=TOL)
                j+=step
        if count != 2:
            raise ValueError("切割轮廓开口或分叉。")
    wires = cq.Wire.combine([e.shape for e in cuts],tol=TOL)
    if not wires or any(not w.IsClosed() for w in wires):
        raise ValueError("切割边不能组成闭合轮廓。")
    faces = [cq.Face.makeFromWires(wire) for wire in wires]
    if any(not f.isValid() or f.Area()<=TOL*TOL for f in faces):
        raise ValueError("切割轮廓存在自交、退化或无法形成有效的平面区域。")

    def inside_count(p, regions):
        states = [BRepClass_FaceClassifier(f.wrapped,p,TOL).State() for f in regions]
        if TopAbs_ON in states:
            raise ValueError("轮廓接触或压痕落在切割边上，无法明确加工。")
        return states.count(TopAbs_IN)

    material_area = 0.
    hole_count = 0
    for i,face in enumerate(faces):
        boundary = wires[i].Edges()[0].positionAt(.5).toPnt()
        depth = inside_count(boundary,faces[:i]+faces[i+1:])
        hole_count += depth % 2
        material_area += (-1 if depth%2 else 1)*face.Area()
    if "holes" in part and hole_count!=part["holes"]:
        raise ValueError("切割孔数与源模型的闭合内切口不符。")
    if part["method"] in ("profile","native_carton") and not math.isclose(material_area,part["area_mm2"],rel_tol=1e-7,abs_tol=1e-5):
        raise ValueError("切割材料面积与源模型截面不符。")
    for edge in folds:
        if inside_count(edge.shape.positionAt(.5).toPnt(),faces)%2!=1:
            raise ValueError("压痕穿过孔洞或位于材料以外。")
    footprint = cq.Compound.makeCompound([e.shape for e in cuts]).BoundingBox()
    width,height = part["blank_size_mm"]
    if max(abs(footprint.xmin),abs(footprint.ymin),abs(footprint.xmax-width),abs(footprint.ymax-height)) > 1e-4:
        raise ValueError("本地加工坐标或展开尺寸与分件报告不符。")
    return {"loops":len(wires),"holes":hole_count,"material_area_mm2":material_area}


def _geometry_key(entity, role=None):
    d = entity.dxf
    def vals(v): return tuple(round(float(x),8) for x in v)
    kind = entity.dxftype()
    if kind == "LINE":
        geometry = (vals(d.start),vals(d.end))
    elif kind in ("CIRCLE","ARC"):
        geometry = (vals(d.center),round(d.radius,8),vals(d.extrusion))
        if kind=="ARC":
            geometry += (round(d.start_angle % 360,8) % 360,round(d.end_angle % 360,8) % 360)
    elif kind == "ELLIPSE":
        geometry = (vals(d.center), vals(d.major_axis), vals(d.extrusion), round(d.ratio,10),
                    round(d.start_param,10),round(d.end_param,10))
    else:
        geometry = (d.degree,d.flags,tuple(vals(p) for p in entity.control_points),
                    tuple(vals(p) for p in entity.fit_points),vals(entity.knots),vals(entity.weights))
    return (kind,role or d.layer,geometry)


def _verify_model_paths(entities, part, model_groups):
    from drafting_linework import prepare_paths

    groups = {role:model_groups.get(part["layers"][role],[]) for role in PROCESSES}
    for role, members in groups.items():
        for entity in members:
            _audit_style(entity.doc,entity,role)
    # Match the local paths before sheet placement, including straight
    # segments split at real manufacturing nodes. Preserve spline parameters.
    strokes, curves, checks = prepare_paths(groups)
    if checks["overlapping_or_zero_length_segments_removed"]:
        raise ValueError("原始模型加工路径有重叠或零长边。")
    expected = Counter(_geometry_key(edge,role) for role,edge in curves)
    for role,start,end in strokes:
        coordinates = tuple(tuple(round(v,8) for v in Vec3(p)) for p in (start,end))
        expected[("LINE",role,coordinates)] += 1
    if expected != Counter(_geometry_key(edge) for _,edge in entities):
        raise ValueError("机用路径的端点、孔位、曲线参数、通道或数量与模型生成的原始几何不符。")


def _export_part(source, model_groups, part, sheet, destination):
    drawing = ezdxf.new("R2013",units=4)
    drawing.header["$MEASUREMENT"] = 1
    local = drawing.modelspace()
    dx,dy = sheet["translation_mm"]
    entities=[]
    for role,(aci,linetype) in PROCESSES.items():
        drawing.layers.new(role,dxfattribs={"color":aci,"linetype":linetype})
        name = part["layers"][role]
        if name != part["layer_prefix"]+"_"+role:
            raise ValueError("分件加工图层映射异常。")
        for src in source.get(name,[]):
            _audit_style(src.doc,src,role)
            item = src.copy()
            item.translate(-dx,-dy,0)
            item.dxf.layer, item.dxf.color, item.dxf.linetype = role,aci,linetype
            local.add_entity(item)
            entities.append((role,item))
    checks = _check_paths(entities,part)
    _verify_model_paths(entities,part,model_groups)
    zoom.extents(local,factor=1.03)
    drawing.saveas(destination)
    readback = ezdxf.readfile(destination)
    audit = readback.audit()
    if readback.units!=4 or audit.errors or audit.fixes:
        raise ValueError("机用 DXF 毫米单位或结构回读失败。")
    expected = Counter(_geometry_key(e) for _,e in entities)
    for item in readback.modelspace():
        if item.dxftype() not in ("LINE","ARC","CIRCLE","ELLIPSE","SPLINE") or item.dxf.layer not in PROCESSES:
            raise ValueError("机用回读出现加工路径之外的对象。")
        _audit_style(readback,item,item.dxf.layer)
    if Counter(_geometry_key(e) for e in readback.modelspace())!=expected:
        raise ValueError("机用 DXF 回读路径、端点或曲线参数不一致。")
    sleeve = {key:part[key] for key in ("pieces_per_instance","seam_side","stock_warning")
              if part["method"]=="sleeve" and key in part}
    return {"id":part["id"], "name":part["name"], "file":destination.name, "quantity":part["quantity"], **sleeve,
            "sha256":hashlib.sha256(destination.read_bytes()).hexdigest(), "blank_size_mm":part["blank_size_mm"],
            "entities":dict(Counter(role for role,_ in entities)), **checks}


def export_machine_paths(drawing_dxf, geometry_report, drawing_report, new_output_dir, model_dxf):
    """Export 1:1 part profiles from saved DXF paths or their readback documents."""
    target = Path(new_output_dir)
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    doc = drawing_dxf if isinstance(drawing_dxf, ezdxf.document.Drawing) else ezdxf.readfile(drawing_dxf)
    audit = doc.audit()
    if doc.units != 4 or audit.errors or audit.fixes or not math.isclose(doc.header["$LTSCALE"],1.):
        raise ValueError("源工程图需为本次生成的毫米图，且通过审计、全局线型比例为 1。")
    parts, sheets = geometry_report["parts"],drawing_report["sheets"]
    by_id = {p["id"]:p for p in parts}
    sheet_ids = {s["id"] for s in sheets}
    if (len(by_id)!=len(parts) or len(sheet_ids)!=len(sheets) or sheet_ids!=by_id.keys()
            or len({p["layer_prefix"] for p in parts})!=len(parts)):
        raise ValueError("分件清单与工程图不匹配。")
    groups = doc.modelspace().groupby(dxfattrib="layer")
    model = model_dxf if isinstance(model_dxf, ezdxf.document.Drawing) else ezdxf.readfile(model_dxf)
    model_audit = model.audit()
    if model.units != 4 or model_audit.errors or model_audit.fixes:
        raise ValueError("模型原始加工几何的单位或结构不符。")
    model_groups = model.modelspace().groupby(dxfattrib="layer")
    result = {"unit":"mm","drawing_scale":1, "step_sha256":geometry_report["step_sha256"],
              "machine_release":False, "parts":[], "skipped":[]}
    target.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        package = Path(tmp)/"paths"
        package.mkdir()
        for i,sheet in enumerate(sheets,1):
            part = by_id[sheet["id"]]
            method = part["method"]
            holds = part.get("machine_hold_reasons", [])
            if holds:
                result["skipped"].append({"id":part["id"],"name":part["name"],"quantity":part["quantity"],
                                          "status":"held","reason":" ".join(holds)})
                continue
            if method in ("section","views"):
                result["skipped"].append({"id":part["id"],"reason":"成型视图没有下料刀路"})
                continue
            if method not in ("profile","cap","sleeve","carton_blank","native_carton"):
                raise ValueError(f"{part['id']}: 不支持该件的加工路径。")
            if method=="native_carton" and not (part.get("template_confirmed") and part.get("dieline_dxf_sha256")):
                raise ValueError(f"{part['id']}: 原生平展为审图件，机用需核实本单工艺刀版与压痕端点。")
            if method in ("cap","sleeve","carton_blank"):
                if not part.get("template_confirmed") or not source_note(part.get("process_basis")):
                    raise ValueError(f"{part['id']}: 展开工艺待核，请在 process.basis 记录本单工艺来源，核实后设 confirmed 为 true。")
                if not part.get("compensation_recorded"):
                    raise ValueError(f"{part['id']}: 请补全两向压线跨度和片高或侧舌的生产尺寸或补偿。")
            model_count = 1 if method=="native_carton" else len(part["source_solids"]) * part["pieces_per_instance"]
            quantity_basis = source_note(part.get("quantity_basis"))
            if part["quantity"] != model_count and not quantity_basis:
                raise ValueError(f"{part['id']}: 每套申报 {part['quantity']} 片，按模型为 {model_count} 片。"
                                 "请核对用量或将本单指定数量的来源填入 quantity_basis。")
            if sheet["node_check"]["overlapping_or_zero_length_segments_removed"]:
                raise ValueError(f"{part['id']}: 原始加工路径有重叠或零长边，须先核实加工通道。")
            try:
                info = _export_part(groups,model_groups,part,sheet,package/f"P{i:02d}.dxf")
            except (ValueError,RuntimeError,ArithmeticError) as ex:
                raise ValueError(f"{part['id']} 的加工路径未发布：{ex}") from ex
            if quantity_basis:
                info["quantity_basis"] = quantity_basis
            result["parts"].append(info)
        if not result["parts"]:
            held = [p for p in result["skipped"] if p.get("status")=="held"]
            if held:
                raise ValueError("单件加工待核："+" ".join(f"{p['id']} {p['name']}：{p['reason']}" for p in held))
            raise ValueError("当前图只有成型视图，没有可导出的平面加工路径。")
        (package/"manifest.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        package.rename(target)
    return result
