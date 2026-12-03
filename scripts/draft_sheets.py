"""Compose editable model-space shop drawing sheets from reviewed, per-part DXF geometry."""
import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unicodedata

import ezdxf
from ezdxf import bbox, zoom
from ezdxf.enums import TextEntityAlignment
from ezdxf.math import BoundingBox, Matrix44, Vec2, intersection_line_line_2d, is_point_in_polygon_2d

from drafting_linework import prepare_paths
from drafting_features import aligned_endpoint, arc_angle, axis_key, check_point, derived, snap_points
from drafting_openings import internal_openings, opening_dimensions
from flute_marks import add_flute_mark


def data(value):
    if isinstance(value, (str, Path)):
        return json.loads(Path(value).read_text(encoding="utf-8-sig"))
    return value


def fmt(v):
    return f"{float(v):.1f}".rstrip("0").rstrip(".")


def size_text(values):
    return " × ".join(fmt(x) for x in values) + " mm"


def as_lines(value):
    if not value:
        return []
    if isinstance(value, (tuple, list)):
        return [s for v in value for s in as_lines(v)]
    return str(value).splitlines()


def wrapped(lines, limit):
    out = []
    for line in lines:
        row, width = "", 0.
        for char in line:
            advance = 1.05 if unicodedata.east_asian_width(char) in ("F","W") else .72
            if width + advance > limit and row:
                out.append(row)
                row, width = "", 0.
            row += char
            width += advance
        out.append(row)
    return out


def plain_text(space, s, point, h, layer, align=TextEntityAlignment.LEFT):
    e = space.add_text(s, dxfattribs={"style":"SHEET_TEXT","layer":layer,"height":h,"color":7})
    e.set_placement(point, align=align)
    return e


def layer(doc, name, role):
    if name in doc.layers:
        return
    doc.layers.new(name, dxfattribs={"color":{"HIDDEN":8,"FOLD":1}.get(role,7),
                   "linetype":"SHEET_DASH" if role in ("FOLD","HIDDEN") else "CONTINUOUS"})


def clone(space, entity, name):
    e = entity.copy()
    e.dxf.layer = name
    e.dxf.color = 256
    for attr in ("true_color","linetype","ltscale","lineweight"):
        if e.dxf.is_supported(attr):
            e.dxf.discard(attr)
    if e.dxftype() in ("TEXT","MTEXT"):
        e.dxf.style = "SHEET_TEXT"
    space.add_entity(e)
    return e


def draw_frame(space, x, w, h, labels):
    """Redraw the landscape paper grid and fixed captions; all value cells stay empty."""
    def point(u, v):
        return (x + u*w/297., v*h/210.)

    def segment(x1, y1, x2, y2):
        space.add_line(point(x1,y1),point(x2,y2),dxfattribs={"layer":"FRAME","color":7})

    for lx,ly,rx,ry in [(0,0,297,210),(10,10,287,200)]:
        segment(lx,ly,rx,ly)
        segment(rx,ly,rx,ry)
        segment(rx,ry,lx,ry)
        segment(lx,ry,lx,ly)
    # The lower and right edges of the title grid coincide with the inner border.
    for v,start,end in [(40,147,287),(34,147,236),(34,269.5,287),
                        (28,147,287),(22,147,287),(16,147,287)]:
        segment(start,v,end,v)
    for u,bottom,top in [(147,10,40),(162,10,40),(175,10,28),(192,10,40),
                         (202.5,10,28),(207,28,40),(236,10,40),(250.9015,10,28),
                         (269.5,10,40),(277.5,22,40)]:
        segment(u,bottom,u,top)
    if labels:
        fields=[("客户名称",154.3539,37),("产品型号",154.3539,31),
                ("图纸名称",199.0903,37.0939),("图纸编码",199.0903,31.0939),
                ("制图签名",154.3975,25.0523),("审核签名",154.4324,19.1569),
                ("业务签名",154.217,13.0785),("变更",197.3367,25.1505),
                ("变更",197.3367,19.1505),("变更",197.3367,13.1505),
                ("单位",273.3763,36.8456),("比例",273.3763,30.8456),
                ("版本",273.3763,24.8456),("共     页",271.5375,19.0899),
                ("第     页",271.5114,13.1422)]
        for value,u,v in fields:
            align = TextEntityAlignment.MIDDLE_LEFT if value.endswith("页") else TextEntityAlignment.MIDDLE_CENTER
            entity=plain_text(space,value,point(u,v),3*h/210.,"FRAME",align)
            entity.dxf.color=3
            entity.dxf.width=.667
    return [*point(147,10),*point(287,40)]


def dimension_style(h):
    return {"dimscale":1,"dimlfac":1,"dimdec":1,"dimzin":8,"dimrnd":1e-6,"dimdsep":46,
            "dimclrd":1,"dimclre":1,"dimclrt":7,"dimtxt":h,"dimtxsty":"SHEET_DIM_TEXT",
            "dimasz":.42*h,"dimgap":.22*h,"dimexo":.16*h,"dimexe":.25*h,
            "dimtad":1,"dimtih":0,"dimtoh":0,"dimblk":"","dimtsz":0}


def finish_dimension(d, h):
    d.render()
    for e in d.dimension.get_geometry_block():
        e.dxf.color = 7 if e.dxftype() in ("MTEXT","TEXT") else 1
        e.dxf.discard("true_color")
    return d.dimension


def witness_style(p1,p2,axis,edge,h,geometry):
    """Shorten only witnesses that would repaint a collinear cut or crease."""
    style=dimension_style(h)
    free=None
    depth=1-axis
    for index,p in enumerate((p1,p2),1):
        near,far=sorted((p[depth],edge))
        for e in geometry:
            if e.dxftype()!="LINE":
                continue
            a,b=e.dxf.start,e.dxf.end
            if max(abs(a[axis]-p[axis]),abs(b[axis]-p[axis]))>1e-5:
                continue
            if min(a[depth],b[depth])+1.e-5 < edge < max(a[depth],b[depth])-1.e-5:
                # The arrow already lands on the material edge. A witness
                # along this side would colour the actual outline red.
                style[f"dimse{index}"]=1
            lo=max(near,min(a[depth],b[depth]))
            hi=min(far,max(a[depth],b[depth]))
            if hi-lo>1e-5:
                distance=min(abs(edge-lo),abs(edge-hi))
                free=distance if free is None else min(free,distance)
    if free is not None:
        limit=min(free,abs(p1[depth]-edge),abs(p2[depth]-edge))
        style.update(dimfxlon=1,dimfxl=max(.04*h,limit-.16*h))
    return style


def linear(space, p1, p2, dtype, side, row, ext, h, geometry, edge=None, along_shift=None):
    is_x = dtype == "x"
    distance = abs(p2[0]-p1[0]) if is_x else abs(p2[1]-p1[1])
    if distance <= 1e-7:
        raise ValueError(f"{dtype} 标注的两条尺寸界线重合。")
    level = row * 3.8*h
    if edge is None:
        edge = ext.extmin.y-level if is_x else ext.extmax.x+level
    base = (p1[0],edge) if is_x else (edge,p1[1])
    d = space.add_linear_dim(base,p1,p2,angle=0 if is_x else 90,dimstyle="Standard",
                             override=witness_style(p1,p2,0 if is_x else 1,edge,h,geometry),
                             dxfattribs={"layer":"DIM","color":1})
    # The numeral sits above its line. Outside arrows alone do not require
    # displacing a readable number into the next segment of a dimension chain.
    narrow = distance < h*(.2+.667*len(fmt(distance)))
    if along_shift is not None:
        mid=Vec2(p1).lerp(Vec2(p2))
        text=(mid.x+along_shift,edge+.8*h) if is_x else (edge-.8*h,mid.y+along_shift)
        d.set_location(text,leader=False)
    elif narrow:
        offset = h*(1.5+.5*len(fmt(distance)))
        text = (max(p1[0],p2[0])+offset,edge+.9*h) if is_x else (edge-.9*h,max(p1[1],p2[1])+offset)
        d.set_location(text,leader=False)
    result = finish_dimension(d, h)
    if narrow and along_shift is None:
        block = result.get_geometry_block()
        limits = bbox.extents(block.query("MTEXT TEXT"))
        # Extend the existing line under the outside numeral, keeping it associated with its slot.
        if limits.has_data:
            along = 0 if is_x else 1
            start = max(p1[along],p2[along])
            for e in block.query("LINE"):
                a,b = e.dxf.start,e.dxf.end
                if abs(a[1-along]-edge)<1e-6 and abs(b[1-along]-edge)<1e-6:
                    start=max(start,a[along],b[along])
            end = limits.extmax[along]+h*.2
            if end>start:
                p,q=((start,edge),(end,edge)) if is_x else ((edge,start),(edge,end))
                block.add_line(p,q,dxfattribs={"layer":"DIM","color":1})
    return result


def aligned_offset(a, b, requested, bounds, h):
    normal=(b-a).normalize().orthogonal()
    choices=[]
    for axis,target in [(0,bounds.extmax.x+3.8*h),(1,bounds.extmin.y-3.8*h)]:
        if abs(normal[axis])<1e-7:
            continue
        sign=(1 if axis==0 else -1)*(1 if normal[axis]>0 else -1)
        clearance=max(sign*(target-p[axis])/normal[axis] for p in (a,b))
        offset=sign*max(clearance,abs(requested))
        choices.append((abs(offset),offset,"right" if axis==0 else "bottom"))
    _,offset,side=min(choices)
    return offset,side


def local_opening(definition, openings, geometry):
    if definition.get("opening_id") is not None:
        return next(h for h in openings if h["id"]==definition["opening_id"])
    def belongs(p,edges):
        try:
            check_point(p,edges)
            return True
        except ValueError:
            return False
    axis=0 if definition["type"]=="x" else 1
    p1,p2=(Vec2(definition[key]) for key in ("p1","p2"))
    for hole in openings:
        on_hole=[belongs(list(p),hole["edges"]) for p in (p1,p2)]
        if all(on_hole):
            return hole
        if not any(on_hole) or abs(p1[1-axis]-p2[1-axis])>1e-5:
            continue
        ref=p2 if on_hole[0] else p1
        reference_edges=hole["outer"]["edges"]+[e for e in geometry if e.dxf.layer.upper().endswith("_FOLD")]
        for edge in reference_edges:
            if edge.dxftype()=="LINE" and abs(edge.dxf.start[axis]-edge.dxf.end[axis])<1e-5 and belongs(list(ref),[edge]):
                if all(is_point_in_polygon_2d(p1.lerp(p2,t),hole["outer"]["polygon"])>=0 for t in (.25,.5,.75)):
                    # A manual clearance chooses the engineering datum for this
                    # opening/axis, replacing the automatically chosen nearest one.
                    definition["feature"]=("opening_x_clearance","opening_y_clearance")[axis]
                    if on_hole[1]:
                        definition["p1"],definition["p2"]=list(p2),list(p1)
                    return hole
    raise ValueError("内部标注须量取同一闭合内孔，或由内孔沿测量轴量至真实的基准边或压线。")


def clear_local_dimension(dim, hole, geometry, previous, h, baseline=()):
    label=bbox.extents(dim.get_geometry_block().query("MTEXT TEXT"))
    points=[Vec2(a,b) for a in (label.extmin.x,label.extmax.x) for b in (label.extmin.y,label.extmax.y)]
    points.extend(baseline)
    key=dim.dxf.handle
    # A label wholly beyond a neighboring crease does not intersect that
    # crease, but belongs to the wrong panel. Check sightlines from the opening.
    center=Vec2(hole["bounds"].center)
    folds=[(Vec2(e.dxf.start),Vec2(e.dxf.end)) for e in geometry
           if e.dxftype()=="LINE" and e not in hole["edges"] and e not in hole["outer"]["edges"]]
    for point in points:
        for segment in folds:
            hit=intersection_line_line_2d((center,point),segment,virtual=False)
            if hit is not None and hit.distance(point)>1e-5 and hit.distance(center)>1e-5:
                return False
    return (all(is_point_in_polygon_2d(p,hole["outer"]["polygon"],abs_tol=1e-5)>=0 for p in points)
            and not any(key in pair for pair in label_overlap(previous+[dim]))
            and not any(issue["dimension"]==key or key in issue["intersecting_entities"]
                        for issue in dimension_line_collisions(previous+[dim],geometry,h)))


def discard_dimension(space, dim):
    name=dim.dxf.geometry
    space.delete_entity(dim)
    if name in space.doc.blocks:
        space.doc.blocks.delete_block(name,safe=False)


def local_linear(space, definition, hole, geometry, previous, h):
    dtype=definition["type"]
    axis=0 if dtype=="x" else 1
    bounds=hole["bounds"]
    feature=definition.get("feature","manual")
    p1,p2=definition["p1"],definition["p2"]
    lo,hi=bounds.extmin[1-axis],bounds.extmax[1-axis]
    # Feature size and clearance occupy different lanes beside the same opening.
    if feature=="opening_x_clearance":
        positions=[(p1[1]+1.7*h),(p1[1]-1.7*h),hi+2*h,lo-2*h]
    elif feature=="opening_y_clearance":
        positions=[p1[0]+2*h,p1[0]-2*h,lo-2*h,hi+2*h]
    else:
        positions=[lo-1.9*h,hi+2*h,lo+2*h,hi-2*h]
    for pos in positions:
        if feature in ("opening_width","opening_height"):
            support=[p for e in hole["edges"] for p in snap_points(e)]
            p1,p2=[min((p for p in support if abs(p[axis]-end[axis])<1.e-5),
                       key=lambda p:abs(pos-p[1-axis])) for end in (p1,p2)]
        # A witness ending on the outer edge has a short CAD overhang. Only the
        # baseline and the actual numeral must fit in solid-view territory.
        baseline=[Vec2(p[0],pos) if axis==0 else Vec2(pos,p[1]) for p in (p1,p2)]
        for shift in (None,0.,-.5*h,.5*h):
            d=linear(space,p1,p2,dtype,None,1,bounds,h,geometry,edge=pos,along_shift=shift)
            if clear_local_dimension(d,hole,geometry,previous,h,baseline):
                return d
            discard_dimension(space,d)
    return None


def local_radius_dimension(space, arc, specified, hole, geometry, previous, h):
    """Place the native radius leader beside a point on this arc in its own plane."""
    center = Vec2(arc.ocs().to_wcs(arc.dxf.center))
    if specified is not None:
        directions = [Vec2.from_deg_angle(specified)]
    else:
        span = (arc.dxf.end_angle - arc.dxf.start_angle) % 360
        angles = [arc.dxf.start_angle + span * fraction for fraction in (.66, .34, .50, .17, .83)]
        directions = [(Vec2(p) - center).normalize() for p in arc.vertices(angles)]
    style = {**dimension_style(h), "dimtmove": 1, "dimtoh": 1, "dimtofl": 0}
    for clearance in (.75, 1.3, 2.):
        for direction in directions:
            mark = center + direction * (arc.dxf.radius + h * clearance)
            item = space.add_radius_dim(center, radius=arc.dxf.radius, location=mark,
                dimstyle="Standard", override=style, dxfattribs={"layer":"DIM", "color":1})
            radial = finish_dimension(item, h)
            if hole is not None:
                clear = clear_local_dimension(radial, hole, geometry, previous, h)
            else:
                key = radial.dxf.handle
                clear = (not any(key in pair for pair in label_overlap(previous + [radial])) and
                         not any(issue["dimension"] == key or key in issue["intersecting_entities"]
                                 for issue in dimension_line_collisions(previous + [radial], geometry, h)))
            if clear:
                return radial
            discard_dimension(space, radial)
    raise ValueError("圆弧周围放不下可读的半径尺寸，请调整视图或指定实际弧上的 angle。")


def add_dimensions(space, specs, geometry, ext, h, flat, features, openings):
    result,placements = [],[]
    used = Counter()
    chains={}
    details=[]
    # Regions, opening identity and measurement provenance come from the
    # reviewed geometry, never from user-supplied coordinates or IDs.
    specs=[{k:v for k,v in s.items() if k not in ("view_bounds","view_gap","opening_id","feature","chain")}
           for s in specs]
    for s in specs:
        if s.get("placement","outside") not in ("inside","outside"):
            raise ValueError("placement 应为 inside 或 outside。")
        if s["type"] in ("x","y"):
            check_point(s["p1"],geometry)
            check_point(s["p2"],geometry)
            if s.get("placement")=="inside":
                s["opening_id"]=local_opening(s, openings, geometry)["id"]
        elif s["type"]=="aligned":
            aligned_endpoint(s["p1"],geometry)
            aligned_endpoint(s["p2"],geometry)
            if s.get("placement")=="inside":
                raise ValueError("aligned 当前使用下方或右方外标，内孔宽高可用 x/y 的 inside 模式。")
        elif s["type"] not in ("diameter","radius"):
            raise ValueError(f"不支持的原生尺寸类型 {s['type']}")
    seen={axis_key(s) for s in specs}
    manual_datums={(s["opening_id"],s["feature"]) for s in specs if "opening_id" in s
                   and s.get("feature") in ("opening_x_clearance","opening_y_clearance")}
    for s in features:
        key=axis_key(s)
        if key not in seen and (s.get("opening_id"),s.get("feature")) not in manual_datums:
            specs.append(s)
            seen.add(key)
    attr = {"layer":"DIM","color":1}
    for definition in specs:
        dtype = definition["type"]
        details.append(definition.get("feature","manual"))
        if dtype=="aligned":
            a,b=Vec2(definition["p1"]),Vec2(definition["p2"])
            offset=float(definition["offset_mm"])
            if a.distance(b)<1e-6 or not math.isfinite(offset) or abs(offset)<1e-6:
                raise ValueError("斜向标注的两端须不同，偏置 offset_mm 须为非零有限毫米值。")
            offset,side=aligned_offset(a,b,offset,ext,h)
            d=space.add_aligned_dim(a,b,offset,dimstyle="Standard",override=dimension_style(h),dxfattribs=attr)
            # ezdxf constructs a rotated linear by default. Set DXF's true aligned
            # subclass so edits preserve endpoint distance rather than a fixed angle.
            d.dimension.dxf.dimtype=(d.dimension.dxf.dimtype & ~15) | 1
            result.append(finish_dimension(d,h))
            placements.append(side)
            continue
        if dtype=="radius":
            center=Vec2(definition["center"])
            radius=definition.get("radius")
            arcs=[e for e in geometry if e.dxftype()=="ARC"
                  and Vec2(e.ocs().to_wcs(e.dxf.center)).distance(center)<1.e-5
                  and (radius is None or abs(float(radius)-e.dxf.radius)<1.e-5)
                  and arc_angle(e,definition.get("angle")) is not None]
            if len(arcs)!=1:
                raise ValueError("半径标注的中心、半径和方向未唯一指向实际圆弧。")
            hole=next((hole for hole in openings if arcs[0] in hole["edges"]),None)
            if definition.get("placement")=="inside" and not hole:
                raise ValueError("内部半径尺寸须取自闭合内孔的圆弧。")
            result.append(local_radius_dimension(space, arcs[0], definition.get("angle"),
                         hole if definition.get("placement") != "outside" else None, geometry, result, h))
            placements.append("near_arc")
            continue
        if dtype == "diameter":
            center = Vec2(definition["center"])
            radius = definition.get("radius")
            candidates = [c for c in geometry if c.dxftype()=="CIRCLE"
                          and Vec2(c.ocs().to_wcs(c.dxf.center)).distance(center)<1e-5
                          and (radius is None or abs(c.dxf.radius-float(radius))<1e-5)]
            if len(candidates)!=1:
                raise ValueError("孔径尺寸的中心/半径未唯一对应到本件的原生圆。")
            circle=candidates[0]
            hole=next((hole for hole in openings if circle in hole["edges"]),None)
            if definition.get("placement")=="inside" and not hole:
                raise ValueError("内部直径标注须取自闭合内孔。")
            inner_dim=None
            if hole and definition.get("placement")!="outside":
                first=float(definition.get("angle",32))
                for angle in (first,first+180,0,90,270):
                    d=space.add_diameter_dim(center,radius=circle.dxf.radius,angle=angle,dimstyle="Standard",
                                             override=dimension_style(h),dxfattribs=attr)
                    candidate=finish_dimension(d,h)
                    if clear_local_dimension(candidate,hole,geometry,result,h):
                        inner_dim=candidate
                        break
                    discard_dimension(space,candidate)
            if inner_dim is not None:
                result.append(inner_dim)
                placements.append("inside")
            else:
                d=space.add_diameter_dim(center,radius=circle.dxf.radius,location=(ext.extmax.x+4*h,center.y),
                        dimstyle="Standard",override={**dimension_style(h),"dimtoh":1,"dimtmove":1},dxfattribs=attr)
                result.append(finish_dimension(d,h))
                placements.append("right")
            continue
        side = definition.get("side","bottom" if dtype=="x" else "right")
        if (dtype,side) not in (("x","bottom"),("x","top"),("y","left"),("y","right")):
            raise ValueError(f"不支持的标注方向 {dtype}/{side}")
        if definition.get("placement")=="inside":
            hole=local_opening(definition,openings,geometry)
            local_dim=local_linear(space,definition,hole,geometry,result,h)
            if local_dim is not None:
                result.append(local_dim)
                placements.append("inside")
                continue
        side = "bottom" if dtype=="x" else "right"
        chain=definition.get("chain")
        row = definition.get("row",chains.get(chain,used[side]+1))
        if not isinstance(row,int) or row<1:
            raise ValueError("尺寸层级 row 须为从 1 开始的整数。")
        used[side]=max(used[side],row)
        if chain:
            chains[chain]=row
        local=definition.get("view_bounds")
        dim_bounds=BoundingBox(local) if local else ext
        edge=None
        if definition.get("view_gap") is not None:
            spacing=min(3.8*h*row,.68*definition["view_gap"])
            edge=dim_bounds.extmin.y-spacing if dtype=="x" else dim_bounds.extmax.x+spacing
        result.append(linear(space,definition["p1"],definition["p2"],dtype,side,row,dim_bounds,h,geometry,edge))
        placements.append(side)
    if flat:
        x0,y0,x1,y1=ext.extmin.x,ext.extmin.y,ext.extmax.x,ext.extmax.y
        result.append(linear(space,(x0,y0),(x1,y0),"x","bottom",used["bottom"]+1,ext,h,geometry))
        result.append(linear(space,(x1,y0),(x1,y1),"y","right",used["right"]+1,ext,h,geometry))
        details.extend(["overall_width","overall_height"])
        placements.extend(["bottom","right"])
    return result, details, placements


def projection_dimensions(part, geometry, names):
    """Measure individual visible projections; view origins are sheet positions, not measurements."""
    result=[]
    view_names={v.get("view","").lower() for v in part.get("views",[])}
    for view in part.get("views",[]):
        name=view.get("view","").lower()
        axes={"front":[(0,"bottom","width"),(1,"right","height")],
              "right":[(0,"bottom","depth")],
              "section":[(0,"bottom","width"),(1,"right","height")],
              "top":[] if "right" in view_names else [(1,"right","depth")]}.get(name,[])
        if not axes:
            continue
        x,y=view["origin_mm"]
        w,h=view["size_mm"]
        if min(w,h)<=0:
            raise ValueError(f"{name} 视图缺少可量取的轮廓。")
        points=[]
        region=BoundingBox()
        for e in geometry:
            if e.dxf.layer!=names.get("SECTION" if name=="section" else "VIEW"):
                continue
            b=bbox.extents([e])
            if not b.has_data or not (x-1e-5<=b.center.x<=x+w+1e-5 and y-1e-5<=b.center.y<=y+h+1e-5):
                continue
            region.extend([b.extmin,b.extmax])
            points.extend(snap_points(e))
        if not region.has_data:
            raise ValueError(f"{name} 在报告标记的位置没有实际视图几何。")
        tol=max(.025,max(w,h)*1e-4)  # DXF spline bounding-box evaluator tolerance
        if max(abs(region.extmin.x-x),abs(region.extmin.y-y),abs(region.size.x-w),abs(region.size.y-h))>tol:
            raise ValueError(f"{name} 图上轮廓与单视图报告的原点/尺寸不一致。")
        for axis,side,term in axes:
            lo,hi=(x,x+w) if axis==0 else (y,y+h)
            lower=[p for p in points if abs(p[axis]-lo)<1e-5]
            upper=[p for p in points if abs(p[axis]-hi)<1e-5]
            near=max if side in ("top","right") else min
            if lower and upper:
                p1,p2=[near(sidepoints,key=lambda p:p[1-axis]) for sidepoints in (lower,upper)]
            else:
                # Dimension the actual projected envelope, e.g. a spline's extremum.
                # Keep unrelated projections out of both witnesses and placement.
                rim=(y+h if side=="top" else y) if axis==0 else (x+w if side=="right" else x)
                p1,p2=((lo,rim),(hi,rim)) if axis==0 else ((rim,lo),(rim,hi))
            # Keep the dimension on this view's own side of the corridor.
            gaps=[]
            for other in part.get("views",[]):
                ox,oy=other["origin_mm"]
                ow,oh=other["size_mm"]
                if axis==0 and min(x+w,ox+ow)>max(x,ox) and oy+oh<y:
                    gaps.append(y-(oy+oh))
                if axis==1 and min(y+h,oy+oh)>max(y,oy) and ox>x+w:
                    gaps.append(ox-(x+w))
            result.append({"type":"xy"[axis],"p1":list(p1),"p2":list(p2),"side":side,"row":1,"view_gap":min(gaps,default=None),
                           "view_bounds":[[x,y,0],[x+w,y+h,0]],"feature":f"view_{name}_{term}"})
    return result


def sheet_notes(part, spec, method, ext, warnings):
    flat = method not in ("views","projection","section")
    formed = spec.get("formed_size_mm") or part.get("outside_mm")
    values = []
    if formed:
        values.append("成型外形 " + size_text(formed))
    if flat:
        size = part.get("blank_size_mm") or [ext.size.x,ext.size.y]
        if method in ("sleeve","cap"):
            tag = "工艺展开" if part.get("template_confirmed") and part.get("compensation_recorded") else "名义展开"
        else:
            tag = "平面轮廓"
        values.append(tag + " " + size_text(size))
    else:
        values.append("正交视图" if method in ("views","projection") else "截面参考")
    th = part.get("thickness_mm") or part.get("wall_mm")
    material = spec.get("material") or part.get("material") or "待填写"
    if th:
        material += "，厚 " + fmt(th) + " mm"
    qty = part.get("quantity",spec.get("quantity"))
    name = spec.get("name") or part.get("name") or part["id"]
    lines = ["品名  "+name, "规格  "+"；".join(values),"材质  "+material,
             "数量  "+(str(qty) if qty is not None else "待填写")]
    details = (as_lines(spec.get("notes") or part.get("notes")) + as_lines(part.get("geometry_basis") or part.get("basis"))
               + as_lines(part.get("process_basis")) + list(warnings))
    if method in ("sleeve","cap") and part.get("template_confirmed") and part.get("compensation_recorded"):
        details.append("已按所给工艺参数展开，实物打样待验证。")
    if not flat:
        details.append("视图仅用于形状核对；下料展开需另行确定。")
    unique = list(dict.fromkeys(details))
    lines += ["备注  "+(unique[0] if unique else "待填写")]+unique[1:]
    return lines


def label_overlap(dimensions):
    text_bounds = [(d.dxf.handle,bbox.extents(d.get_geometry_block().query("MTEXT TEXT"))) for d in dimensions]
    return [[a,b] for i,(a,one) in enumerate(text_bounds) for b,two in text_bounds[i+1:]
            if one.has_data and two.has_data and min(one.extmax.x,two.extmax.x)-max(one.extmin.x,two.extmin.x)>1e-4
            and min(one.extmax.y,two.extmax.y)-max(one.extmin.y,two.extmin.y)>1e-4]


def dimension_line_collisions(dims, geometry, height):
    """Test numeral envelopes against other dimension strokes and sheet geometry."""
    from ezdxf.path import make_path

    def intersects(a,b,box):
        low,high=0.,1.
        for i in (0,1):
            # Ignore grazing of glyph extents by a tangential boundary.
            left,right=box.extmin[i]+height*.035,box.extmax[i]-height*.035
            if left>=right:
                return False
            step=b[i]-a[i]
            if abs(step)<1e-12:
                if a[i]<left or a[i]>right:
                    return False
            else:
                t,u=sorted(((left-a[i])/step,(right-a[i])/step))
                low,high=max(low,t),min(high,u)
            if low>=high:
                return False
        return True

    segments=[]
    for e in geometry:
        if e.dxftype()=="LINE":
            segments.append((e.dxf.handle,e.dxf.start,e.dxf.end))
        elif e.dxftype() in ("CIRCLE","ARC","ELLIPSE","SPLINE","LWPOLYLINE","POLYLINE"):
            pts=list(make_path(e).flattening(max(.002,height*.015)))
            segments.extend((e.dxf.handle,a,b) for a,b in zip(pts,pts[1:]))
    for d in dims:
        segments.extend((d.dxf.handle,e.dxf.start,e.dxf.end) for e in d.get_geometry_block().query("LINE"))
    issues=[]
    for d in dims:
        bounds=bbox.extents(d.get_geometry_block().query("TEXT MTEXT"))
        hits={str(handle) for handle,a,b in segments if handle!=d.dxf.handle and intersects(a,b,bounds)}
        if hits:
            issues.append({"dimension":d.dxf.handle,"intersecting_entities":sorted(hits)})
    return issues


def draft_sheets(geometry_dxf, geometry_report, job, out_dxf):
    report, job = data(geometry_report),data(job)
    source = ezdxf.readfile(geometry_dxf)
    if source.units!=4 or str(report.get("units","mm")).lower()!="mm":
        raise ValueError("几何图和报告均须以毫米为单位。")
    doc = ezdxf.new("R2013")
    doc.units = 4
    doc.header["$MEASUREMENT"]=1
    doc.styles.new("SHEET_TEXT", dxfattribs={"font":"simsun.ttc"})
    dim_font = doc.styles.new("SHEET_DIM_TEXT", dxfattribs={"font":"simsun.ttc", "width":.667})
    dim_font.set_extended_font_data("宋体")
    doc.linetypes.new("SHEET_DASH",dxfattribs={"description":"Dashed","pattern":[4,2.8,-1.2]})
    for name, aci in [("FRAME",7),("DIM",1),("INFO",7)]:
        doc.layers.new(name,dxfattribs={"color":aci})
    specs = {str(p["id"]):p for p in job.get("parts",[])}
    geometry = {}
    for e in source.modelspace():
        geometry.setdefault(e.dxf.layer.upper(),[]).append(e)
    sheets = []
    space = doc.modelspace()
    x = 0.
    ids = set()
    for part in report["parts"]:
        key = str(part["id"])
        if key in ids:
            raise ValueError(f"{key} 重复的分件编号。")
        ids.add(key)
        spec = specs.get(key,{})
        method = part.get("method") or part.get("kind","profile")
        flat = method not in ("views","projection","section")
        prefix = part.get("layer_prefix") or key
        names = part.get("layers") or {s:prefix+"_"+s for s in ("CUT","FOLD","VIEW","HIDDEN","SECTION","NOTES")}
        names = {r.upper():n for r,n in names.items()}
        groups={r:geometry.get(n.upper(),[]) for r,n in names.items()}
        drawn=[]
        for role,name in names.items():
            layer(doc,name,role)
        strokes,curves,checks = prepare_paths(groups)
        for role,a,b in strokes:
            style = doc.layers.get(names[role]).dxf
            drawn.append(space.add_line(a,b,dxfattribs={"layer":names[role],"color":style.color,
                                                         "linetype":style.linetype}))
        for role,e in curves:
            edge = clone(space,e,names[role])
            style = doc.layers.get(names[role]).dxf
            edge.dxf.color, edge.dxf.linetype = style.color, style.linetype
            drawn.append(edge)
        for role,entities in groups.items():
            if role in ("CUT","FOLD"):
                continue
            for e in entities:
                if e.dxftype() not in ("LINE","ARC","CIRCLE","ELLIPSE","SPLINE","LWPOLYLINE","POLYLINE","TEXT","MTEXT"):
                    raise ValueError(f"{key} 视图/附注含未支持的图元 {e.dxftype()}")
                drawn.append(clone(space,e,names[role]))
        contour = [e for e in drawn if not flat or e.dxf.layer==names.get("CUT")]
        ext=bbox.extents(contour)
        if not ext.has_data or ext.size.x<1e-8 or ext.size.y<1e-8:
            raise ValueError(f"{key} 缺少可排版的二维几何。")
        h = max(2.5,min(23., max(ext.size.x,ext.size.y)/55))
        openings=internal_openings(contour) if flat else []
        if flat:
            features=[]
            if spec.get("auto_feature_dimensions",True):
                folds=[e for e in drawn if e.dxf.layer==names.get("FOLD")]
                features=opening_dimensions(openings,folds)+derived(drawn,names.get("CUT"),names.get("FOLD"),ext)
        else:
            features = projection_dimensions(part,drawn,names)
        part_warnings = as_lines(part.get("warnings"))
        if checks["cut_nodes_with_degree_other_than_two"]:
            part_warnings.append("刀线存在开口或分叉节点，需复核轮廓。")
        if method in ("sleeve","cap") and not (part.get("template_confirmed") and part.get("compensation_recorded")):
            part_warnings.append("名义展开，折压补偿及接头工艺待核。")
        view_labels=[]
        for view in part.get("views",[]):
            if "origin_mm" in view and "size_mm" in view and not groups.get("NOTES"):
                vx,vy=view["origin_mm"]; vw,vh=view["size_mm"]
                labelname=view.get("view") or view.get("name","")
                labelname={"FRONT":"主视","TOP":"俯视","RIGHT":"右视","SECTION":"剖视"}.get(labelname.upper(),labelname)
                if labelname:
                    view_labels.append(plain_text(space,labelname,(vx+vw/2,vy+vh+h*.33),h*.65,"INFO",TextEntityAlignment.CENTER))
        # Use the finished frame as the paper scale. A large flat and a small
        # perforated insert can otherwise print with very different numeral sizes.
        ratio = 297./210.
        paper_text=4.5
        dim_h=1.55*h
        for attempt in range(8):
            dims,sources,placements=add_dimensions(space,spec.get("dimensions",[]),drawn,ext,dim_h,flat,features,openings)
            collisions=label_overlap(dims)
            line_conflicts=dimension_line_collisions(dims,drawn,dim_h)
            warnings=list(part_warnings)
            if collisions:
                warnings.append("存在尺寸文字重叠，需调整标注层级。")
            if line_conflicts:
                warnings.append("有尺寸文字与图线相交，需复核标注位置。")
            body=bbox.extents(drawn+view_labels+dims)
            words=wrapped(sheet_notes(part,spec,method,ext,warnings),25)
            nh=h*.82
            notes=[plain_text(space,s,(body.extmax.x+3*h,body.extmax.y-nh*(1.2+1.9*i)),nh,"INFO")
                   for i,s in enumerate(words)]
            body.extend(bbox.extents(notes))
            height=max(body.size.x/(ratio-.096)+6*h, body.size.y/.74+7*h,30*h)
            if abs(dim_h*210./height-paper_text)<.025 or attempt==7:
                break
            for d in dims:
                discard_dimension(space,d)
            for e in notes:
                space.delete_entity(e)
            dim_h=paper_text*height/210.
        marks,mark_report=add_flute_mark(space,part,spec,names,drawn,dims,h)
        drawn+=view_labels+notes+dims+marks
        width=ratio*height
        dx=x+.048*height+2*h-body.extmin.x
        dy=.2*height+2*h-body.extmin.y
        transform=Matrix44.translate(dx,dy,0)
        for e in drawn:
            e.transform(transform)
        title=draw_frame(space,x,width,height,bool(job.get("title_labels",True)))
        sheets.append({"id":key,"method":method,"source_solids":part.get("source_solids",[]),
            "frame_mm":[x,0,x+width,height],"title_mm":title,"translation_mm":[dx,dy],
            "dimension_values_mm":[d.get_measurement() for d in dims],"node_check":checks,
            "dimension_sources":sources,"dimension_placements":placements,"flute_mark":mark_report,
            "dimension_text_height_mm":dim_h,"dimension_paper_height_mm":dim_h*210./height,
            "dimension_text_collisions":collisions,"dimension_line_collisions":line_conflicts,"warnings":warnings})
        x+=width+max(height*.06,10)
    if not sheets:
        raise ValueError("没有可排版的分件。")
    zoom.extents(space,factor=1.03)
    target=Path(out_dxf)
    target.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as td:
        path=Path(td)/"sheet.dxf"
        doc.saveas(path)
        reopened=ezdxf.readfile(path)
        checked=reopened.audit()
        if checked.errors or checked.fixes:
            raise ValueError("排版 DXF 回读审计失败。")
        expected=sum(len(s["dimension_values_mm"]) for s in sheets)
        if len(reopened.modelspace().query("DIMENSION"))!=expected:
            raise ValueError("原生尺寸回读数量不符。")
        os.replace(path,target)
    return {"units":"mm","sheets":sheets,"production_release":False,"native_dimensions":expected}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    for field in ("geometry_dxf","geometry_report","job","out_dxf"):
        cli.add_argument(field,type=Path)
    cli.add_argument("--report",type=Path)
    args=cli.parse_args()
    result=draft_sheets(args.geometry_dxf,args.geometry_report,args.job,args.out_dxf)
    encoded=json.dumps(result,ensure_ascii=False,indent=2)
    if args.report:
        args.report.write_text(encoded,encoding="utf-8")
    else:
        print(encoded)
