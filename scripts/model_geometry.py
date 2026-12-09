"""Extract selected packaging components from STEP into separate millimetre DXF layers."""

import argparse
from collections import defaultdict
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from itertools import chain, count

import cadquery as cq
from cadquery.occ_impl.exporters.dxf import DxfDocument
import ezdxf
from OCP.BRepLib import BRepLib
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from step_inventory import digest, inventory, read_solids
from part_categories import part_category, packaging_identity
from pallet_bom import make_pallet_bom


class CannotFlatten(ValueError):
    """The geometry or supplied manufacturing choices do not define a flat pattern."""


def plane_for(face, x_direction=None):
    normal = face.normalAt()
    lines = sorted((e for e in face.outerWire().Edges() if e.geomType() == "LINE"),
                   key=lambda e: e.Length(), reverse=True)
    if x_direction is not None:
        axis = unit_vector(x_direction, "profile_x_axis")
        if abs(axis.dot(normal)) > 1e-6:
            raise ValueError("profile_x_axis must be in the selected profile plane.")
    elif lines:
        axis = (lines[0].endPoint() - lines[0].startPoint()).normalized()
        values = axis.toTuple()
        if max(values, key=abs) < 0:
            axis = -axis
    else:
        axis = cq.Vector(1, 0, 0) if abs(normal.x) < .9 else cq.Vector(0, 1, 0)
        axis = (axis - normal * normal.dot(axis)).normalized()
    return cq.Plane(face.Center(), xDir=axis, normal=normal)


def discrepancy(a, b):
    """Boolean differences in both directions reject equal-volume shapes with different features."""
    return max(sum(abs(s.Volume()) for s in difference.Solids()) for difference in (a.cut(b), b.cut(a)))


def is_rectangle(wire):
    edges = wire.Edges()
    if len(edges) != 4 or any(e.geomType() != "LINE" for e in edges):
        return False
    bounds = wire.BoundingBox()
    return (bounds.zlen < 1e-5 and min(bounds.xlen, bounds.ylen) > 1e-5
            and abs(cq.Face.makeFromWires(wire).Area() - bounds.xlen*bounds.ylen) < max(1e-5, bounds.xlen*bounds.ylen*1e-8))


def recognize_box(solid):
    # One open rim in a cap and two in a sleeve. Verify all six faces' worth of material
    # by rebuilding the solid before interpreting the opening as packaging geometry.
    faces = solid.Faces()
    if len(faces) not in (10, 11) or any(f.geomType() != "PLANE" for f in faces):
        return None
    for face in faces:
        if len(face.innerWires()) != 1:
            continue
        plane = plane_for(face)
        rim = plane.toLocalCoords(face)
        outer, inner = rim.outerWire(), rim.innerWires()[0]
        if not is_rectangle(outer) or not is_rectangle(inner):
            continue
        b, h = outer.BoundingBox(), inner.BoundingBox()
        walls = [h.xmin-b.xmin, b.xmax-h.xmax, h.ymin-b.ymin, b.ymax-h.ymax]
        t = sum(walls)/4
        if t <= 1e-5 or max(abs(x-t) for x in walls) > 1e-5 or t > .15*min(b.xlen, b.ylen):
            continue
        local = plane.toLocalCoords(solid)
        limits = local.BoundingBox()
        depth = limits.zlen
        through = len(faces) == 10
        # A shallow rectangular washer has an exact pierced-plate profile.
        if through and depth <= 4*t:
            continue
        if depth <= t or abs(limits.zmax) > 1e-5:
            continue
        z0 = limits.zmin
        stock = cq.Solid.makeBox(b.xlen, b.ylen, depth, (b.xmin, b.ymin, z0))
        bottom = z0 if through else z0+t
        cavity = cq.Solid.makeBox(h.xlen, h.ylen, -bottom, (h.xmin, h.ymin, bottom))
        residual = discrepancy(local, stock.cut(cavity))
        if residual < max(.0001, solid.Volume()*1e-9):
            return {"kind": "sleeve" if through else "cap", "outside_mm": [b.xlen,b.ylen,depth],
                    "wall_mm": t, "midplane_mm": [b.xlen-t,b.ylen-t], "shape_residual_mm3": residual}
    return None


def unit_vector(values, name):
    if not isinstance(values, (list,tuple)) or len(values)!=3:
        raise ValueError(f"{name} must be a three-dimensional direction.")
    vector = cq.Vector(*(finite(v, name) for v in values))
    if vector.Length < 1e-8:
        raise ValueError(f"{name} cannot be zero.")
    return vector.normalized()


def constant_profile(solid, spec):
    faces = sorted((f for f in solid.Faces() if f.geomType() == "PLANE"), key=lambda f: f.Area(), reverse=True)
    volume = solid.Volume()
    tolerance = max(1e-5, volume*1e-9)
    chosen = unit_vector(spec["profile_normal"], "profile_normal") if "profile_normal" in spec else None
    declared = finite(spec["thickness_mm"],"thickness_mm") if "thickness_mm" in spec else None
    if declared is not None and declared <= 0.:
        raise ValueError("thickness_mm 必须为正。")
    for first in faces:
        area = first.Area()
        normal = first.normalAt()
        if chosen is not None and chosen.dot(normal)<1-1e-7:
            continue
        for other in faces:
            if abs(area - other.Area()) > max(1e-5, area*1e-8) or normal.dot(other.normalAt()) > -.99999999:
                continue
            depth = (first.Center() - other.Center()).dot(normal)
            if depth <= 1e-7 or abs(area * depth-volume) > tolerance:
                continue
            if declared is not None and not math.isclose(depth,declared,rel_tol=1e-8,abs_tol=1e-5):
                continue
            candidate = cq.Solid.extrudeLinear(first, -normal*depth)
            residual = discrepancy(solid, candidate)
            if residual <= tolerance:
                plane = plane_for(first, spec.get("profile_x_axis"))
                profile = plane.toLocalCoords(first)
                return profile, {"kind":"extrusion", "thickness_mm":depth, "area_mm2":area,
                                 "holes":len(first.innerWires()), "shape_residual_mm3":residual,
                                 "profile_normal":list(normal.toTuple()), "profile_x_axis":list(plane.xDir.toTuple())}
    raise CannotFlatten("未识别为等截面直挤出件或受支持的均匀厚矩形围框/盖；可使用三视图模式。")


def design_parameter(options, key, maximum=None):
    raw = options.get(key)
    if raw is None or raw == "":
        raise CannotFlatten(f"名义展开需要输入 {key}（mm）。")
    if isinstance(raw, bool):
        raise CannotFlatten(f"{key} 必须是以毫米表示的数值。")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise CannotFlatten(f"{key} 必须是以毫米表示的数值。") from None
    if not math.isfinite(value) or value <= 0 or maximum is not None and value >= maximum:
        raise CannotFlatten(f"{key} 必须大于 0" + (f"，小于 {maximum:g} mm。" if maximum else "。"))
    return value


def finite(value, field):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number.")
    return float(value)


def adjusted(options, absolute, correction, original):
    if absolute in options and correction in options:
        raise ValueError(f"Supply either {absolute} or {correction}, not both.")
    key = absolute if absolute in options else correction
    values = options.get(key, [0.]*len(original))
    values = [values] if not isinstance(values,(tuple,list)) else values
    if len(values) != len(original):
        raise ValueError(f"{key} requires {len(original)} value(s).")
    resolved = [finite(v,key)+(0. if key==absolute else d) for v,d in zip(values,original)]
    if min(resolved) <= 0.:
        raise ValueError(f"{key} produces a nonpositive dimension.")
    return resolved, key in options


def sleeve_exceeds_sheet(length, width):
    # Ignore only STEP roundoff at the nominal millimetre boundary.
    return length > 2500. + 1e-7 or width > 1700. + 1e-7


def source_note(value):
    note = value.strip() if isinstance(value, str) else ""
    # Older reports could serialize a JSON null as the literal word "None".
    return "" if note.casefold() in ("null", "none", "待核", "待确认", "未知") else note


def slot_width(process, default_mm, maximum):
    """Resolve only the width of a slot called for by this carton pattern."""
    value = process.get("slot_mm")
    if value is not None and value != "":
        return design_parameter(process,"slot_mm",maximum),"work_order"
    if default_mm is None:
        return None,None
    return design_parameter({"default_slot_mm":default_mm},"default_slot_mm",maximum),"local_default"


def blank(box, options, *, default_slot_mm=None):
    a, b = box["midplane_mm"]
    h = box["outside_mm"][2]
    (a,b), spans_known = adjusted(options,"panel_spans_mm","panel_adjust_mm",[a,b])
    basis = source_note(options.get("basis"))
    info = {**box, "thickness_mm":box["wall_mm"], "applied_panel_spans_mm":[a,b],
            "process_basis":basis,"template_confirmed":options.get("confirmed") is True and bool(basis)}
    if box["kind"] == "sleeve":
        (h,), height_known = adjusted(options,"height_mm","height_adjust_mm",[h])
        seam = design_parameter(options, "seam_mm")
        full_length = seam + 2 * (a+b)
        required = 2 if sleeve_exceeds_sheet(full_length,h) else 1
        pieces = options.get("pieces_per_instance", required)
        if type(pieces) is not int or pieces not in (1,2):
            raise ValueError("围框 process.pieces_per_instance 应为 1 或 2。")
        if pieces < required:
            raise ValueError("围框整张生产展开超过 2500 × 1700 mm 的拆片阈值，请按两片接出图。")
        side = options.get("seam_side","left")
        if side not in ("left","right"):
            raise ValueError("围框 process.seam_side 应为 left 或 right。")
        spans = [seam, a, b] if pieces == 2 else [seam, a, b, a, b]
        if side == "right":
            spans.reverse()
        nodes = [0.]
        for span in spans:
            nodes.append(nodes[-1]+span)
        w = nodes[-1]
        points = [(x,0) for x in nodes]+[(x,h) for x in reversed(nodes)]
        fold = [((x,0),(x,h)) for x in nodes[1:-1]]
        return points, fold, {**info,"blank_size_mm":[w,h],"one_piece_size_mm":[full_length,h],
                              "pieces_per_instance":pieces,"seam_mm":seam,"seam_side":side,
                              "stock_warning":"单片按当前楞向仍超拆片阈值，请核对排料板幅。"
                                              if sleeve_exceeds_sheet(w,h) else "",
                              "compensation_recorded":spans_known and height_known,
                              "basis":"按成型围框核对四面，用工艺压线跨度、片高及钉条宽度绘制单张下料。"}
    (f,), flap_known = adjusted(options,"flap_mm","flap_adjust_mm",[h-box["wall_mm"]/2])
    slot,source = slot_width(options,default_slot_mm,min(2*f, a, b))
    if slot is None:
        raise CannotFlatten("四槽盖需本单 slot_mm 或本机 default_slot_mm。")
    w, height = a+2*f,b+2*f
    g = slot/2
    x0, x1 = f, f+a
    lo, hi = f, f+b
    points = [(0,0),(x0-g,0),(x0-g,lo),(x0+g,lo),(x0+g,0),
              (x1-g,0),(x1-g,lo),(x1+g,lo),(x1+g,0),(w,0),(w,height),
              (x1+g,height),(x1+g,hi),(x1-g,hi),(x1-g,height),
              (x0+g,height),(x0+g,hi),(x0-g,hi),(x0-g,height),(0,height)]
    fold = [((x,lo),(x,hi)) for x in (x0,x1)]
    for y in (lo,hi):
        fold.extend([((l,y),(r,y)) for l,r in ((0,x0-g),(x0+g,x1-g),(x1+g,w))])
    return points, fold, {**info, "blank_size_mm":[w,height], "pieces_per_instance":1,"slot_mm":slot,"slot_source":source,
                          "compensation_recorded":spans_known and flap_known,
                          "slot_depth_mm":f, "slot_count":4, "basis":"四槽直壁盖，槽宽按工艺表，压线与侧舌按所列调整量或确认尺寸生成。"}


def write_profile(drawing, profile, layer):
    b = profile.BoundingBox()
    flat = profile.translate((-b.xmin, -b.ymin, -b.zmin))
    drawing.add_shape(cq.Workplane("XY").newObject(flat.Edges()), layer)
    return [b.xlen,b.ylen]


def write_blank(drawing, points, folds, layers):
    def line(a, b, layer):
        drawing.msp.add_line(a,b,dxfattribs={"layer":layers[layer]})
    nodes = [pt for segment in folds for pt in segment]
    for a, b in zip(points, points[1:]+points[:1]):
        # Split straight cuts at any crease endpoint, retaining native topology.
        dx,dy = b[0]-a[0],b[1]-a[1]
        length2 = dx*dx+dy*dy
        stops = {0.:a,1.:b}
        for pt in nodes:
            t=((pt[0]-a[0])*dx+(pt[1]-a[1])*dy)/length2
            if 0<t<1 and math.dist(pt,(a[0]+t*dx,a[1]+t*dy))<1e-7:
                stops[t]=pt
        chain=[stops[t] for t in sorted(stops)]
        for p,q in zip(chain,chain[1:]):
            line(p,q,"CUT")
    for a, b in folds:
        line(a,b,"FOLD")


def visible_intervals(edges):
    """Draw shared projected board edges once, preserving all real endpoints."""
    lines=defaultdict(list)
    result=[]
    for edge in edges:
        if edge.geomType()!="LINE":
            result.append(edge)
            continue
        a,b=edge.startPoint(),edge.endPoint()
        u=(b-a).normalized()
        if u.x < -1e-8 or (abs(u.x)<=1e-8 and u.y<0):
            u=-u
        key=(round(u.x,8),round(u.y,8),round(u.x*a.y-u.y*a.x,6))
        lines[key].append((edge,a,b,u))
    for intervals in lines.values():
        if len(intervals)==1:
            result.append(intervals[0][0])
            continue
        _,origin,_,u=intervals[0]
        events=defaultdict(int)
        for _,a,b,_ in intervals:
            left,right=sorted(round((p-origin).dot(u),7) for p in (a,b))
            events[left]+=1
            events[right]-=1
        previous,coverage=None,0
        for position,change in sorted(events.items()):
            if coverage and position-previous>1e-7:
                result.append(cq.Edge.makeLine(origin+u*previous,origin+u*position))
            previous,coverage=position,coverage+change
    return result


def view_edges(solid, direction, right, *, hidden=True, clean_lines=False):
    hlr = HLRBRep_Algo()
    hlr.Add(solid.wrapped)
    hlr.Projector(HLRAlgo_Projector(gp_Ax2(gp_Pnt(), gp_Dir(*direction), gp_Dir(*right))))
    hlr.Update()
    hlr.Hide()
    result = HLRBRep_HLRToShape(hlr)
    groups = {}
    for layer, compounds in (("VIEW", [result.VCompound(),result.Rg1LineVCompound(),result.OutLineVCompound()]),
                             ("HIDDEN", [result.HCompound(),result.OutLineHCompound()])):
        if layer=="HIDDEN" and not hidden:
            groups[layer]=[]
            continue
        edges = []
        for compound in compounds:
            if compound.IsNull():
                continue
            BRepLib.BuildCurves3d_s(compound, 1e-6)
            edges.extend(cq.Shape.cast(compound).Edges())
        groups[layer] = [e for e in edges if e.Length() > 1e-7]
    if not groups["VIEW"]:
        raise ValueError("原生投影未返回可见边。")
    if groups["HIDDEN"]:
        # On an orthographic view the rear edge of a box can fall exactly on its
        # front outline. Retain only hidden intervals not occupied by a visible curve.
        hidden = cq.Compound.makeCompound(groups["HIDDEN"]).cut(cq.Compound.makeCompound(groups["VIEW"]))
        groups["HIDDEN"] = [e for e in hidden.Edges() if e.Length() > 1e-7]
    if clean_lines:
        groups={role:visible_intervals(edges) for role,edges in groups.items()}
    return groups, cq.Compound.makeCompound(groups["VIEW"]).BoundingBox()


def put_edges(drawing, edges, layer, offset):
    if edges:
        drawing.add_shape(cq.Workplane("XY").newObject([e.translate(offset) for e in edges]), layer)


def draw_views(drawing, shape, layers, section=None, *, isometric=False, profile_front=False):
    specs = [("front",(0,-1,0),(1,0,0)), ("top",(0,0,1),(1,0,0)), ("right",(1,0,0),(0,1,0))]
    views = [(name,*view_edges(shape,n,x,clean_lines=isometric)) for name,n,x in specs]
    front,top = views[0][2],views[1][2]
    # A dimensioned through-profile also has slot datums on its right edge.
    # Reserve a full annotation column between that outline and its edge view.
    span=max(front.xlen,front.ylen)
    gap_fraction=.20
    if isometric:
        span=max(span,top.ylen)
        gap_fraction=.90 if profile_front else .48
    pad=max(12.,gap_fraction*span)
    placed=[]
    for name, groups, box in views:
        x = front.xlen+pad if name=="right" else 0.
        y = front.ylen+pad if name=="top" else 0.
        if not (profile_front and name=="front"):
            for role,edges in groups.items():
                put_edges(drawing,edges,layers[role],(x-box.xmin,y-box.ymin,0))
        placed.append({"view":name,"origin_mm":[x,y],"size_mm":[box.xlen,box.ylen],
                       "visible_edges":len(groups["VIEW"]),"hidden_edges":len(groups["HIDDEN"])})
    if section is not None:
        if not isinstance(section,dict) or section.get("confirmed") is not True or not str(section.get("basis") or "").strip():
            raise ValueError("剖面需要记录选择剖切位置的依据并确认。")
        axis=str(section.get("axis","")).lower()
        if axis not in ("x","y","z"):
            raise ValueError("剖面 axis 应为源装配坐标系的 x、y 或 z。")
        coordinate=finite(section.get("coordinate_mm"),"section.coordinate_mm")
        i="xyz".index(axis)
        bb=shape.BoundingBox()
        if not getattr(bb,axis+"min")+1e-7 < coordinate < getattr(bb,axis+"max")-1e-7:
            raise ValueError("剖面未穿过实体内部。")
        center=[(bb.xmin+bb.xmax)/2,(bb.ymin+bb.ymax)/2,(bb.zmin+bb.zmax)/2]
        center[i]=coordinate
        normal=[0,0,0]
        normal[i]=1
        plane=cq.Plane(center,xDir=(0,1,0) if axis=="x" else (1,0,0),normal=normal)
        size=2*bb.DiagonalLength+1
        cutter=cq.Face.makeFromWires(cq.Workplane(plane).rect(size,size).val())
        faces=shape.intersect(cutter).Faces()
        if not faces or any(not f.isValid() or f.Area()<1e-8 for f in faces):
            raise ValueError("确认的剖切面没有可读截面。")
        sections=cq.Compound.makeCompound([plane.toLocalCoords(f) for f in faces])
        box=sections.BoundingBox()
        x=max(front.xlen,top.xlen)+pad
        y=max(front.ylen,views[2][2].ylen)+pad
        put_edges(drawing,sections.Edges(),layers["SECTION"],(x-box.xmin,y-box.ymin,-box.zmin))
        placed.append({"view":"section","origin_mm":[x,y],"size_mm":[box.xlen,box.ylen],
                       "axis":axis,"coordinate_mm":coordinate,"basis":section["basis"],
                       "offset_from_min_mm":coordinate-getattr(bb,axis+"min"),
                       "section_faces":len(faces),"area_mm2":sum(f.Area() for f in faces)})
    if isometric:
        direction, right = (1,-1,1), (1,1,0)
        groups,box=view_edges(shape,direction,right,hidden=False,clean_lines=True)
        # Three views leave the upper right open. An additional section already
        # occupies that cell, so put the overview just to its right instead.
        x=front.xlen+pad
        y=front.ylen+pad
        if section is not None:
            x+=max(views[2][2].xlen,placed[-1]["size_mm"][0])+pad
        put_edges(drawing,groups["VIEW"],layers["ISO"],(x-box.xmin,y-box.ymin,0))
        placed.append({"view":"isometric","origin_mm":[x,y],"size_mm":[box.xlen,box.ylen],
                       "visible_edges":len(groups["VIEW"]),"hidden_edges":0,
                       "direction":list(direction),"x_axis":list(right),"scale":1})
    size=[max(row["origin_mm"][i]+row["size_mm"][i] for row in placed) for i in (0,1)]
    return {"views":placed,"size_mm":size,"basis":"沿源装配坐标作第三角法正交投影，剖视按指定位置求精确平面交集。"}


def load_step(path, reference_shapes=None, product_names=None, assembly_paths=None):
    return [cq.Solid(shape) for shape in read_solids(path, reference_shapes, product_names, assembly_paths)]


def paired_sleeve_size(spec, candidates, solids, paths):
    from production_native import measure_sleeve_pair
    pair = spec.get("paired_sleeve_solids")
    own = spec["solid_indices"]
    if not isinstance(pair,list) or len(pair)!=3 or len(own)!=3 or any(type(i) is not int for i in pair):
        return None
    peers = [p for _,_,p,_,_ in candidates if p["solid_indices"]==pair and
             p.get("paired_sleeve_solids")==own and p.get("method")=="native_carton"]
    if len(peers)!=1 or set(pair).intersection(own):
        return None
    def parents(row):
        family = str(row.get("name","")).casefold()
        return {tuple(path[:pos]) for i in row["solid_indices"] for path in paths.get(i,())
                for pos,node in enumerate(path) if node.casefold()==family}
    branch = parents(spec)
    if len(branch)!=1 or branch!=parents(peers[0]):
        return None
    return measure_sleeve_pair([solids[i-1] for i in own],[solids[i-1] for i in pair])


def native_formed_size(selected, indices, names):
    """Use the closed box walls and its physical glue-tab hinge as the LWH axes."""
    from auto_carton import _panel_keys
    from production_native import _plate
    bodies = dict(zip(indices, selected, strict=True))
    try:
        _, tab, wall, up = _panel_keys(bodies, names)
        side = _plate(bodies[wall])[0]
        if abs(side.dot(up)) > 1e-6:
            return None
        across = up.cross(side).normalized()
        counts = [0, 0]
        for key, body in bodies.items():
            if key == tab:
                continue
            normal = _plate(body)[0]
            if abs(normal.dot(up)) > 1-1e-6:
                continue
            if abs(normal.dot(side)) > 1-1e-6:
                counts[0] += 1
            elif abs(normal.dot(across)) > 1-1e-6:
                counts[1] += 1
            else:
                return None
        if counts != [2, 2]:
            return None
        shape = cq.Compound.makeCompound(selected)
        bounds = cq.Plane(shape.Center(), xDir=side, normal=up).toLocalCoords(shape).BoundingBox()
        return [max(bounds.xlen,bounds.ylen), min(bounds.xlen,bounds.ylen), bounds.zlen]
    except ValueError:
        return None


def foam_stock_size(shape):
    """Measure a full rectangular backing face and the foam depth normal to it."""
    faces = [f for f in shape.Faces() if f.geomType()=="PLANE"]
    if not faces:
        return None
    face = max(faces,key=lambda f:f.Area())
    plane = plane_for(face)
    rim = plane.toLocalCoords(face).outerWire()
    if not is_rectangle(rim):
        return None
    base = rim.BoundingBox()
    stock = plane.toLocalCoords(shape).BoundingBox()
    if abs(stock.xlen-base.xlen)>1e-5 or abs(stock.ylen-base.ylen)>1e-5:
        return None
    return [max(stock.xlen,stock.ylen), min(stock.xlen,stock.ylen), stock.zlen]


def draw_part(drawing, spec, selected, layers, job_dir=None, carton_family=None):
    method=spec.get("method")
    category=part_category(spec)
    body=selected[0]
    if any(not s.isValid() or s.Volume()<=0 for s in selected):
        raise ValueError("选定实体未通过几何有效性检查。")
    from native_carton import draw_native_carton, named_carton_body
    if "_shell_plan" in spec:
        from production_parts import shell_blank
        plan = spec["_shell_plan"]
        info = shell_blank(drawing,spec,layers,spec["production_kind"],plan)
        info["formed_size_mm"] = plan["formed_size_mm"]
        info["formed_size_basis"] = "成型壳体的实测外尺寸"
        return info
    if method in ("cap", "sleeve", "profile") and named_carton_body(spec.get("name")):
        raise ValueError("半页箱本体须使用已核对的原生平展 native_carton 或同版刀图；仅有成型体时可选 views。")
    if method=="native_carton":
        return draw_native_carton(drawing,spec,selected,layers,job_dir,carton_family)
    if spec.get("representative_rigid_match"):
        if (category!="epe" or method not in ("profile","views") or not spec.get("group_basis")
                or spec.get("representative_rotations_z_deg") is not None):
            raise ValueError("珍珠棉刚体归并须提供归并依据，使用轮廓或三视图。")
        from native_carton import rigid_match
        residuals=[0.] + [rigid_match(body,other) for other in selected[1:]]
        representative=dict(spec)
        del representative["representative_rigid_match"]
        result=draw_part(drawing,representative,[body],layers,job_dir,carton_family)
        result.update(representative_rigid_match=True,instance_residuals_mm3=residuals)
        return result
    rotations=spec.get("representative_rotations_z_deg")
    if rotations is not None and method not in ("views","section"):
        raise ValueError("代表件旋转归并仅用于 views 或 section。")
    if method in ("views","section"):
        if method=="section" and not spec.get("section"):
            raise ValueError("请提供已确认的剖切轴、坐标及依据。")
        if category=="pallet" and rotations is not None:
            raise ValueError("栈板整托按装配坐标合并选中的木件，不能把板件或脚墩旋转归并为代表件。")
        if category=="epe" and rotations is None and len(selected)>1:
            if not str(spec.get("group_basis") or "").strip():
                raise ValueError("每种珍珠棉单独出图。若为相同实例，请记录 group_basis 及各件与代表件的朝向。")
            rotations=[0]*len(selected)
        residuals=[]
        if rotations is not None:
            if (not isinstance(rotations,list) or len(rotations)!=len(selected) or not rotations or
                    any(type(a) not in (int,float) or not math.isfinite(a) for a in rotations) or
                    rotations[0]!=0 or not str(spec.get("group_basis") or "").strip()):
                raise ValueError("代表件须填写归并依据及逐实例绕 Z 轴旋转角，首件为 0 度。")
            for instance,angle in zip(selected,rotations):
                rotated=instance.rotate((0,0,0),(0,0,1),angle) if angle else instance
                aligned=rotated.translate(body.Center()-rotated.Center())
                delta=discrepancy(body,aligned)
                if delta>max(1e-5,body.Volume()*1e-9):
                    raise ValueError("按指定刚体旋转和平移后，实例与代表件的实体不一致，须分图。")
                residuals.append(delta)
        assembly=body if len(selected)==1 or rotations is not None else cq.Compound.makeCompound(selected)
        info=draw_views(drawing,assembly,layers,spec.get("section") if method=="section" else None,
                        isometric=category in ("pallet","epe"))
        if category=="epe":
            stock = foam_stock_size(assembly)
            if stock:
                info.update(formed_size_mm=stock,formed_size_basis="棉件整幅矩形面的长宽及垂直于该面的总厚度")
        if rotations is not None:
            info.update(representative_rotations_z_deg=rotations,instance_residuals_mm3=residuals)
        info["pieces_per_instance"]=1
        return info
    if method not in ("profile","sleeve","cap"):
        raise ValueError("method 只支持 profile、sleeve、cap、native_carton、views、section。")
    if len(selected)>1:
        if not str(spec.get("group_basis") or "").strip():
            raise ValueError("多实体共用一件图纸时请记录材质、楞向和关键特征一致的 group_basis。")
        for other in selected[1:]:
            aligned=other.translate(body.Center()-other.Center())
            if discrepancy(body,aligned)>max(1e-5,body.Volume()*1e-9):
                raise ValueError("所选多个实体平移后形状或方向不同，应拆为独立部件图或分别核对。")
    if method=="profile":
        profile,info=constant_profile(body,spec)
        info["size_mm"]=info["blank_size_mm"]=write_profile(drawing,profile,layers["CUT"])
        if category=="epe":
            # Reuse the verified cutting outline as the front projection. The same
            # 2-D coordinates still identify every old slot, hole and machining path.
            face_plane=cq.Plane((0,0,0),xDir=info["profile_x_axis"],normal=info["profile_normal"])
            oriented=face_plane.toLocalCoords(body).rotate((0,0,0),(1,0,0),90)
            projections=draw_views(drawing,oriented,layers,isometric=True,profile_front=True)
            front=projections["views"][0]
            if max(abs(a-b) for a,b in zip(front["size_mm"],info["blank_size_mm"]))>1e-4:
                raise ValueError("珍珠棉加工轮廓与主视图的边界不符。")
            info.update(views=projections["views"],profile_front=True,
                        formed_size_mm=[*sorted(info["blank_size_mm"],reverse=True),info["thickness_mm"]],
                        formed_size_basis="棉件加工轮廓的长宽及实测厚度")
        info.update(pieces_per_instance=1,basis="从真实实体取外轮廓及内孔，按实测厚度拉伸并与原体作双向布尔差核对。")
        return info
    box=recognize_box(body)
    if not box or box["kind"]!=method:
        raise ValueError("实体与等厚矩形围框/盖模板的完整几何不符；改用多视或经复核的手工展开。")
    if "thickness_mm" in spec and not math.isclose(finite(spec["thickness_mm"],"thickness_mm"),
                                                   box["wall_mm"],rel_tol=1e-8,abs_tol=1e-5):
        raise ValueError("给定板厚与模型实测壁厚不符，请确认版本及使用的展开依据。")
    process=spec.get("process",{})
    if not isinstance(process,dict):
        raise ValueError("process 必须是工艺参数对象。")
    # Earlier job files explicitly identified this two-piece construction by
    # its part name before pieces_per_instance was a process field.
    if method=="sleeve" and spec.get("name")=="两片式围框" and "pieces_per_instance" not in process:
        process={**process,"pieces_per_instance":2}
    points,folds,info=blank(box,process,default_slot_mm=spec.get("_default_slot_mm"))
    write_blank(drawing,points,folds,layers)
    info["holes"]=0  # These verified rectangular templates have no closed internal cuts.
    info["size_mm"]=info["blank_size_mm"]
    return info


def prepare_geometry(step_path, job, out_dxf, *, job_dir=None):
    """Write each selected packaging part at its own (0,0) on P<n>_* layers.

    STEP solid_indices are one-based and use the order returned by inventory().
    quantity is the total number of depicted blanks or assemblies per packing set.
    All dimensions and section coordinates are in mm. Explicit root-level
    step_sha256 (optional) binds the reviewed selection to the model revision.
    """
    report, _ = prepare_geometry_with_readback(step_path, job, out_dxf, job_dir=job_dir)
    return report


def prepare_geometry_with_readback(step_path, job, out_dxf, *, job_dir=None):
    """Return the generated-part report and its audited disk readback."""
    step, target=Path(step_path),Path(out_dxf)
    if target.suffix.lower()!=".dxf" or step.resolve()==target.resolve():
        raise ValueError("输出必须是独立的 DXF 文件。")
    identity=digest(step)
    if job.get("step_sha256") and str(job["step_sha256"]).lower()!=identity:
        raise ValueError("STEP 校验值与已选件版本不一致。")
    references, names, assembly_paths = [], {}, {}
    solids=load_step(step,references,names,assembly_paths)
    exclusions=job.get("reference_exclusions",{})
    if (not isinstance(exclusions,dict) or
            set(exclusions)!={str(r["reference_index"]) for r in references} or
            any(not isinstance(reason,str) or not reason.strip() for reason in exclusions.values())):
        raise ValueError("请按 inspect 的 reference_shapes 逐个核对独立几何，在 reference_exclusions 填写每个编号及排除依据。")
    if references and not job.get("step_sha256"):
        raise ValueError("含独立参考几何的作业须绑定 inspect 的 step_sha256。")
    specs=job.get("parts")
    if not isinstance(specs,list) or not specs:
        raise ValueError("先按 inventory 结果选取明确的包装件。")
    from production_sizes import load_production_profile
    from production_parts import carton_kind, material_code, shell_plan
    profile = load_production_profile()
    extra_numbers = count(len(specs)+1)
    drawing=DxfDocument()
    drawing.document.units=4
    drawing.document.linetypes.new("VIEW_HIDDEN",dxfattribs={"description":"Hidden edge","pattern":[6,4,-2]})
    parts,used,ids=[],set(),set()
    skipped=[]
    product_indices = {i for row in specs if isinstance(row,dict) and row.get("role")=="product"
                       and isinstance(row.get("solid_indices"),list) for i in row["solid_indices"] if type(i) is int}
    candidates = []
    for n,spec in enumerate(specs,1):
        if not isinstance(spec,dict):
            raise ValueError("每个部件必须单独给出选件记录。")
        pid=spec.get("id",f"P{n}")
        if not isinstance(pid,str) or not pid.strip() or pid in ids:
            raise ValueError("部件 id 为空或重复。")
        ids.add(pid)
        role=spec.get("role")
        if role not in (None,"unknown","packaging","product","assembly","reference"):
            raise ValueError(f"{pid} 的 role 须说明是包装分件、产品、总装、参考件或待核件 unknown。")
        indices=spec.get("solid_indices")
        if (not isinstance(indices,list) or not indices or
                any(type(i) is not int or not 1<=i<=len(solids) for i in indices) or len(indices)!=len(set(indices))):
            raise ValueError(f"{pid} 的 solid_indices 需为不重复的 1 至 {len(solids)} 的实体编号。")
        overview=spec.get("assembly_reference",False)
        if type(overview) is not bool:
            raise ValueError("assembly_reference 须为 true 或 false。")
        entry={"id":pid,"name":spec.get("name",pid),"source_solids":indices}
        if role!="packaging" or overview:
            reason=source_note(spec.get("selection_basis"))
            skipped.append({**entry,"reason":"assembly" if overview else role or "unknown",
                            **({"detail":reason} if reason else {})})
            continue
        eligible, basis = packaging_identity(spec,names,assembly_paths,product_indices)
        if not eligible:
            skipped.append({**entry,"reason":"selection_unverified","detail":basis,
                            "source_product_names":{str(i):names[i] for i in indices if i in names},
                            "source_assembly_paths":{str(i):assembly_paths[i] for i in indices if i in assembly_paths}})
            continue
        candidates.append((n,pid,spec,part_category(spec),basis))
    # Only eligible pieces may suppress another sheet as part of a pallet or an
    # assembly overview. A rejected or unknown selection must not hide valid work.
    pallet_groups = [set(row["solid_indices"]) for _,_,row,category,_ in candidates if category=="pallet"]
    detail_indices = {i for _,_,row,_,_ in candidates if row.get("method")!="views" or len(row["solid_indices"])==1
                      or row.get("representative_rotations_z_deg") is not None for i in row["solid_indices"]}
    for n,pid,spec,category,basis in candidates:
        indices=spec["solid_indices"]
        if category!="pallet" and any(set(indices)<=members for members in pallet_groups):
            skipped.append({"id":pid,"name":spec.get("name",pid),"source_solids":indices,"reason":"part_of_pallet"})
            continue
        if (category not in ("pallet","epe") and spec.get("method")=="views" and len(indices)>1
                and spec.get("representative_rotations_z_deg") is None and detail_indices.intersection(indices)):
            skipped.append({"id":pid,"name":spec.get("name",pid),"source_solids":indices,
                            "reason":"assembly"})
            continue
        if used.intersection(indices):
            raise ValueError(f"{pid} 引用了其他部件已使用的实体。")
        used.update(indices)
        prefix=f"P{n}"
        layers={role:f"{prefix}_{role}" for role in ("CUT","FOLD","VIEW","HIDDEN","SECTION","NOTES")}
        if category in ("epe","pallet"):
            layers["ISO"]=f"{prefix}_ISO"
        if category=="pallet" and spec.get("method")!="section":
            spec={**spec,"method":"views"}
        if category=="epe" and spec.get("method") not in ("profile","views","section"):
            raise ValueError(f"{pid} 的珍珠棉须选择 views、section 或等截面下料 profile。")
        for role,layer in layers.items():
            style="VIEW_HIDDEN" if role=="HIDDEN" else "CONTINUOUS"
            drawing.add_layer(layer,color={"HIDDEN":8,"FOLD":1}.get(role,7),linetype=style)
        try:
            selected=[solids[i-1] for i in indices]
            from native_carton import check_tree_selection
            family=check_tree_selection(spec,assembly_paths,{"closed","cerrado","成型","闭合"})
            # The profile is injected by the local runtime. Ignore reserved keys in a job.
            spec = {k:v for k,v in spec.items() if not k.startswith("_")}
            if isinstance(profile,dict):
                spec["_default_slot_mm"] = profile.get("default_slot_mm")
            kind = carton_kind(spec)
            paired_inner = (paired_sleeve_size(spec,candidates,solids,assembly_paths)
                            if spec.get("paired_sleeve_solids") and spec["method"]=="native_carton" else None)
            proc = spec.get("process") or {}
            if type(proc.get("trial_only",False)) is not bool:
                raise ValueError("process.trial_only 须为布尔值。")
            trial = proc.get("trial_only") is True or bool(source_note(spec.get("trial_process")))
            if trial:
                spec["_trial_only"]=True
            method = spec["method"]
            material_issue = ""
            if method in ("native_carton","sleeve","cap") or (kind and method=="views"):
                source_labels = [spec.get("name"),family,*[names.get(i) for i in indices]]
                for i in indices:
                    source_labels.extend(chain.from_iterable(assembly_paths.get(i, ())))
                material = material_code(profile,spec,source_labels)
                if isinstance(profile,dict) and not material and source_note(spec.get("material")):
                    material_issue = "模型或作业单已有材料描述，但未匹配到本机唯一的工艺牌号，请确认该用料对应的牌号。"
                if method == "native_carton" and (not proc.get("confirmed") or trial and not proc.get("dieline_dxf")):
                    spec.update(_production_profile=profile,_production_material=material)
                    if profile and material and paired_inner:
                        spec["production_input"]={"datum":"inner","dimensions_mm":paired_inner}
                elif (kind and method in ("sleeve","cap","views")
                      and (len(selected)==1 or (spec.get("group_basis") and all(
                          discrepancy(selected[0],s.translate(selected[0].Center()-s.Center())) <= max(1e-5,s.Volume()*1e-9)
                          for s in selected[1:])))
                      and not (proc.get("confirmed") and source_note(proc.get("basis")) and
                               ("panel_spans_mm" in proc or "panel_adjust_mm" in proc) and
                               any(k in proc for k in ("height_mm","height_adjust_mm","flap_mm","flap_adjust_mm")))):
                    plan = shell_plan(selected[0],spec,profile,material)
                    if plan and plan["status"]=="calculated":
                        shell_method = "sleeve" if kind=="sleeve" else "cap" if kind.endswith("_cap") else "carton_blank"
                        spec = {**spec,"method":shell_method,"production_kind":kind,"_shell_plan":plan}
                    elif plan:
                        spec["_review_reason"] = plan["reason"]
            if spec.get("method")=="native_carton":
                info=draw_part(drawing,spec,selected,layers,job_dir or step.parent,family)
                if paired_inner:
                    length,width,height=paired_inner
                    t=info["thickness_mm"]
                    info.update(formed_size_mm=[length+2*t,width+2*t,height],formed_size_basis="配套围框共同成型的外尺寸")
                else:
                    formed=native_formed_size(selected,indices,names)
                    if formed:
                        info.update(formed_size_mm=formed,formed_size_basis="原生成型箱体沿箱壁和接舌铰轴实测的外尺寸")
            else:
                info=draw_part(drawing,spec,selected,layers)
            if info.get("production_status")=="calculated":
                rows = profile.get("materials",{})
                board = rows.get(material) or next((r for r in rows.values() if isinstance(r,dict)
                                                 and material in r.get("aliases",[])),{})
                if type(board.get("corrugated")) is bool:
                    info["corrugated"]=board["corrugated"]
                if kind:
                    info["production_kind"]=kind
            if (kind or method in ("native_carton","sleeve","cap")) and "production_status" not in info:
                if info.get("template_confirmed") and (info.get("compensation_recorded") or info.get("dieline_dxf_sha256")):
                    info["production_status"]="verified_drawing"
                else:
                    info.update(production_status="review",production_reason=spec.get("_review_reason") or material_issue or
                                "需核实本机材料、箱型、成型尺寸或同版工艺。")
            if material_issue and info.get("production_reason")=="模型与作业单没有可核对的板材标识。":
                info["production_reason"]=material_issue
            if category=="pallet":
                info["pallet_bom"]=make_pallet_bom(spec,{i:solids[i-1] for i in indices},discrepancy,specs)
        except ValueError as exc:
            raise ValueError(f"{pid} ({spec.get('name') or pid}): {exc}") from exc
        method=spec["method"]
        assembly=method in ("views","section")
        folded=method in ("sleeve","cap","carton_blank")
        default_count=1 if method=="native_carton" or (assembly and "instance_residuals_mm3" not in info) else len(indices)*info["pieces_per_instance"]
        quantity=spec.get("quantity",default_count)
        if type(quantity) is not int or quantity<=0:
            raise ValueError(f"{pid} 的 quantity 必须是实际正整数件数。")
        warnings=[]
        quantity_basis=source_note(spec.get("quantity_basis"))
        if method=="sleeve" or (method=="carton_blank" and info.get("production_status")=="calculated"):
            if quantity % info["pieces_per_instance"]:
                raise ValueError(f"{pid} 的 quantity 应为每套实际下料片数，两片接须按实际箱体数换算片数。")
            if quantity!=default_count and not quantity_basis:
                raise ValueError(f"{pid} 选中的围框按分片实为每套 {default_count} 片；不同用量须给出 quantity_basis。")
            if info["stock_warning"]:
                warnings.append(info["stock_warning"])
        if folded and info.get("production_status")!="calculated" and not(info["template_confirmed"] and info["compensation_recorded"]):
            warnings.append("纸箱展开仍属方案；请确认工艺来源、最终压线间距及侧舌或箱片高度。")
        if method=="native_carton" and not info["template_confirmed"] and info.get("production_status")!="calculated":
            warnings.append("模型平展的成对铰轴仅为审图折位，生产压痕及折压补偿待同版刀图核对。")
        if assembly:
            warnings.append("该图描述组件/零件的成型几何；刀路、分层加工和粘合应另行核对。")
        if quantity!=default_count and not quantity_basis:
            warnings.append(f"填报数量 {quantity} 与选中实体按模板计数 {default_count} 不同，请复核每套用量。")
        holds = spec.get("machine_hold_reasons", [])
        if not isinstance(holds,list) or any(not isinstance(h,str) or not h.strip() for h in holds):
            raise ValueError(f"{pid}: machine_hold_reasons 须是待核加工事项的文字数组。")
        # Earlier review jobs only recorded a measured interference in the part notes.
        notes = spec.get("notes") or []
        notes = notes.splitlines() if isinstance(notes,str) else notes
        legacy_holds = [line for line in notes if isinstance(line,str) and "装配让位尺寸待核" in line]
        if holds or legacy_holds:
            info["machine_hold_reasons"] = list(dict.fromkeys([*info.get("machine_hold_reasons",[]),*holds,*legacy_holds]))
        info.update(id=pid,kind=method,method=method,layer_prefix=prefix,layers=layers,
                    part_category=category,selection_basis=basis,
                    source_solids=indices,solid=indices[0],name=spec.get("name",pid),
                    material=spec.get("material",""),quantity=quantity,notes=spec.get("notes",""),
                    origin_mm=[0.,0.],geometry_basis=info["basis"],warnings=warnings)
        for key in ("machine_size_mm","machine_layout","nominal_size_mm","dimensions","quantity_basis","group_basis","assembly_reference"):
            if key in spec:
                info[key]=spec[key]
        first_sheet=len(parts)
        parts.append(info)
        for page,(fragment,sibling) in enumerate(info.pop("_other_blanks", []),2):
            # One formed carton may yield several different manufactured blanks.
            new_prefix = f"P{next(extra_numbers)}"
            new_layers = {role:f"{new_prefix}_{role}" for role in layers}
            for role,new_name in new_layers.items():
                drawing.add_layer(new_name,color={"HIDDEN":8,"FOLD":1}.get(role,7),
                                  linetype="VIEW_HIDDEN" if role=="HIDDEN" else "CONTINUOUS")
                for edge in fragment.msp.query(f'*[layer=="{layers[role]}"]'):
                    copy = edge.copy()
                    copy.dxf.layer = new_name
                    drawing.msp.add_entity(copy)
            item_id = f"{pid}-blank-{new_prefix}"
            if item_id in ids:
                raise ValueError("生产分片的名称与已有分件编号重复。")
            ids.add(item_id)
            info.setdefault("source_job_id", pid)
            part_name = spec.get("name",pid)
            info["name"] = f"{part_name}（第1片）"
            parts.append({**info,**sibling,"name":f"{part_name}（第{page}片）",
                          "id":item_id,"layer_prefix":new_prefix,"layers":new_layers})
        if trial:
            reason="仅确认试样做法，生产刀版待签。"
            for sheet in parts[first_sheet:]:
                holds=sheet.get("machine_hold_reasons",[])
                sheet.update(trial_only=True,production_status="review",production_reason=reason,
                             trial_basis=source_note(proc.get("basis")) or source_note(spec.get("trial_process")),
                             template_confirmed=False,machine_hold_reasons=list(dict.fromkeys([*holds,reason])))
                if sheet.get("slot_source")=="verified_drawing":
                    sheet["slot_source"]="trial_drawing"
    if not parts:
        details = [f"{row['id']}：{row.get('detail','实体用途待核。')}" for row in skipped
                   if row["reason"] in ("selection_unverified","unknown")]
        raise ValueError("本单没有已核实的包装制造分件。" + " ".join(details))
    if digest(step)!=identity:
        raise ValueError("读取过程中 STEP 已变更，请重新确认实体编号。")
    target.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as work:
        candidate=Path(work)/"parts.dxf"
        drawing.document.saveas(candidate)
        check=ezdxf.readfile(candidate)
        audit=check.audit()
        if audit.errors or audit.fixes or check.units!=4 or not len(check.modelspace()):
            raise ValueError("分件 DXF 回读失败。")
        os.replace(candidate,target)
    result={"schema_version":1,"units":"mm","step_sha256":identity,"geometry_dxf_sha256":digest(target),"solid_count":len(solids),
            "total_solids":len(solids),"parts":parts,"unselected":sorted(set(range(1,len(solids)+1))-used),
            "machine_release":False}
    if skipped:
        result["excluded_parts"]=skipped
        overview_solids={i for row in skipped if row["reason"]=="assembly" for i in row["source_solids"]}
        if overview_solids:
            result["assembly_reference_solids"]=sorted(overview_solids)
    if references:
        result["excluded_reference_shapes"]=[{**r,"reason":exclusions[str(r["reference_index"])]} for r in references]
    return result, check


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step",type=Path)
    parser.add_argument("job",type=Path,nargs="?")
    parser.add_argument("output_dxf",type=Path,nargs="?")
    parser.add_argument("--inventory",action="store_true",help="List one-based solid IDs and their bounds.")
    parser.add_argument("--report",type=Path)
    args=parser.parse_args()
    paths=[p.resolve() for p in (args.step,args.job,args.output_dxf,args.report) if p is not None]
    if len(paths)!=len(set(paths)):
        parser.error("输入 STEP、参数、输出 DXF 和报告应是不同文件。")
    if args.inventory:
        if args.job or args.output_dxf:
            parser.error("--inventory accepts only the input STEP and optional --report.")
        result=inventory(args.step)
    else:
        if not args.job or not args.output_dxf:
            parser.error("Supply the job JSON and output DXF, or use --inventory.")
        result=prepare_geometry(args.step,json.loads(args.job.read_text(encoding="utf-8-sig")),args.output_dxf,
                                job_dir=args.job.resolve().parent)
    serialized=json.dumps(result,indent=2,ensure_ascii=False)
    if args.report:
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(serialized,encoding="utf-8")
    else:
        print(serialized)


if __name__=="__main__":
    main()
