"""Compose editable model-space shop drawing sheets from reviewed, per-part DXF geometry."""
import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unicodedata

import ezdxf
from ezdxf import bbox
from ezdxf.enums import TextEntityAlignment
from ezdxf.math import BoundingBox, Matrix44, Vec2, intersection_line_line_2d, is_point_in_polygon_2d

from drafting_linework import prepare_paths
from drafting_features import aligned_endpoint, arc_angle, axis_key, check_point, derived, snap_points
from drafting_openings import internal_openings, opening_dimensions
from dimension_witness import outer_witness_anchor
from part_categories import part_category
from sheet_frames import VIEW_NAMES, reframe_sheets
from flute_marks import add_flute_mark
from title_logo import add_title_logo
from title_profile import effective_title_values


def data(value):
    if isinstance(value, (str, Path)):
        return json.loads(Path(value).read_text(encoding="utf-8-sig"))
    return value


def fmt(v, places=1):
    return f"{float(v):.{places}f}".rstrip("0").rstrip(".")


def size_text(values):
    return "*".join(fmt(x,places=5) for x in values)


def as_lines(value):
    if not value:
        return []
    if isinstance(value, (tuple, list)):
        return [s for v in value for s in as_lines(v)]
    return str(value).splitlines()


def note_layout(lines):
    """Lay out the editable note in A4 paper units before scaling the sheet."""
    # A full-width SimSun glyph is 1.46 cap heights before applying the
    # reference STYLE width of .667. Reserve extra space for font metrics.
    def rows_at(width, height):
        rows = []
        for line in (row for field in lines for row in field.splitlines()):
            tokens = re.findall(r"\d+(?:\.\d+)?(?:\*\d+(?:\.\d+)?)*(?: mm)?|[A-Za-z0-9_.-]+|.", line)
            row, advance = "", 0.
            for token in tokens:
                weights = [height*(1.04 if unicodedata.east_asian_width(c) in ("F","W") else .55)
                           for c in token]
                length = sum(weights)
                pieces = [(token,length)] if length < width-height else zip(token,weights)
                for piece,delta in pieces:
                    limit = width if piece[0] in "，。：；、）】" else width-height*1.2
                    if row and advance+delta > limit:
                        rows.append(row)
                        row, advance = "", 0.
                    row += piece
                    advance += delta
            rows.append(row)
        return rows

    height = 5.1
    while True:
        for width in (103., 115., 128.):
            rows = rows_at(width, height)
            # A 3-on-5 pitch plus ascent/descent and a small clearance below.
            text_height = height * (1.67 * len(rows) + .5)
            if text_height <= 148.:
                return rows, width, height, text_height
        # Particularly long user-supplied remarks stay in the same entity.
        height *= .93


def note_text(rows):
    # Prevent project text from becoming MTEXT commands, fields or symbols.
    def literal(row):
        return (row.replace("\\","\\\\").replace("{",r"\{").replace("}",r"\}")
                .replace("^","^ ").replace("%","{%}"))
    return r"\P".join(literal(row) for row in rows)


def plain_text(space, s, point, h, layer, align=TextEntityAlignment.LEFT):
    e = space.add_text(s, dxfattribs={"style":"SHEET_TEXT","layer":layer,"height":h,"color":7})
    e.set_placement(point, align=align)
    return e


def layer(doc, name, role):
    if name in doc.layers:
        return
    doc.layers.new(name, dxfattribs={"color":{"HIDDEN":8,"FOLD":1}.get(role,7),
                   "linetype":"SHEET_DASH" if role=="HIDDEN" else "CONTINUOUS"})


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


def draw_frame(space, x, w, h, labels, values, page, total):
    """Draw the reference title grid and fit supplied values to their own cells."""
    def point(u, v):
        return (x + u*w/297., v*h/210.)

    def segment(x1, y1, x2, y2):
        space.add_line(point(x1,y1),point(x2,y2),dxfattribs={"layer":"FRAME","color":7})

    def cell_text(value, left, right, y):
        if not value:
            return
        text = space.add_mtext(note_text([value]), dxfattribs={
            "layer":"TITLE_VALUES", "color":7, "style":"SHEET_DIM_TEXT",
            "insert":point((left+right)/2,y), "attachment_point":5, "char_height":2.8*h/210.})
        measured = bbox.extents([text]).size.x
        available = (right-left-1.6)*w/297.
        if measured > available:
            text.dxf.char_height *= available/measured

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
        if values.get("pagination") == "auto":
            fields=fields[:-2] + [(label,u,v) for v in (19,13) for label,u in
                                  (("共" if v==19 else "第",272.3),("页",284.3))]
        for value,u,v in fields:
            align = TextEntityAlignment.MIDDLE_LEFT if " " in value else TextEntityAlignment.MIDDLE_CENTER
            entity=plain_text(space,value,point(u,v),3*h/210.,"FRAME",align)
            entity.dxf.color=3
            entity.dxf.width=.667
    cells = [
        ("customer",162,192,37), ("product_model",162,192,31),
        ("drawing_title",207,236,37), ("drawing_number",207,236,31),
        ("drawn_by",162,175,25), ("checked_by",162,175,19), ("sales_by",162,175,13),
        ("change_1",202.5,236,25), ("change_2",202.5,236,19), ("change_3",202.5,236,13),
        ("unit",277.5,287,37), ("scale",277.5,287,31), ("revision",277.5,287,25)]
    for field, left, right, y in cells:
        cell_text(values.get(field),left,right,y)
    if values.get("pagination") == "auto":
        cell_text(str(total),274.3,282.3,19)
        cell_text(str(page),274.3,282.3,13)
    add_title_logo(space,x,w,h)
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


def linear(space, p1, p2, dtype, side, row, ext, h, geometry, edge=None, along_shift=None, *, places=1):
    is_x = dtype == "x"
    distance = abs(p2[0]-p1[0]) if is_x else abs(p2[1]-p1[1])
    if distance <= 1e-7:
        raise ValueError(f"{dtype} 标注的两条尺寸界线重合。")
    level = row * 3.8*h
    if edge is None:
        edge = ext.extmin.y-level if is_x else ext.extmax.x+level
    base = (p1[0],edge) if is_x else (edge,p1[1])
    d = space.add_linear_dim(base,p1,p2,angle=0 if is_x else 90,dimstyle="Standard",
                             override={**dimension_style(h),"dimdec":places},
                             dxfattribs={"layer":"DIM","color":1})
    # The numeral sits above its line. Outside arrows alone do not require
    # displacing a readable number into the next segment of a dimension chain.
    text_length = len(fmt(distance,places))
    narrow = distance < h*(.2+.667*text_length)
    if along_shift is not None:
        mid=Vec2(p1).lerp(Vec2(p2))
        text=(mid.x+along_shift,edge+.8*h) if is_x else (edge-.8*h,mid.y+along_shift)
        d.set_location(text,leader=False)
    elif not is_x and distance < h*(1.1+.667*text_length):
        # On a short vertical interval place the number beside its own arrows.
        # Moving it upward would label the next interval in the same chain.
        d.dimension.dxf.text_rotation=0
        d.set_location((edge+h*(.55+.40*text_length),(p1[1]+p2[1])*.5),leader=False)
    elif narrow:
        offset = h*(1.5+.5*text_length)
        text = (max(p1[0],p2[0])+offset,edge+.9*h) if is_x else (edge-.9*h,max(p1[1],p2[1])+offset)
        d.set_location(text,leader=False)
    result = finish_dimension(d, h)
    if narrow and is_x and along_shift is None:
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


class RadiusClearanceError(ValueError):
    """No position beside this arc is readable at the attempted text height."""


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
    raise RadiusClearanceError("圆弧周围放不下可读的半径尺寸，请调整视图或指定实际弧上的 angle。")


def add_dimensions(space, specs, geometry, ext, h, flat, features, openings, views=(), *, native_hinges=False, places=1):
    result,placements = [],[]
    used = Counter()
    chains={}
    occupied={}
    details=[]
    linear_layout = {}
    # Regions, opening identity and measurement provenance come from the
    # reviewed geometry, never from user-supplied coordinates or IDs.
    specs=[{k:v for k,v in s.items() if k not in ("view_bounds","view_gap","opening_id","feature","chain")}
           for s in specs]
    # Manual dimensions in a projection use that view's datums as well.
    for s in specs:
        if "view" in s:
            target=next((v for v in views if v["view"]==s["view"]),None)
            if target is None or target["view"]=="isometric" or s["type"] not in ("x","y"):
                raise ValueError("视图局部线性标注须指定本件已有的视图名称和 x/y 类型。")
            x,y=target["origin_mm"]
            w,height=target["size_mm"]
            for key in ("p1","p2"):
                point=s[key]
                if len(point)!=2 or not (0-1e-5<=point[0]<=w+1e-5 and 0-1e-5<=point[1]<=height+1e-5):
                    raise ValueError("局部尺寸取点超出指定的投影或剖视图。")
                s[key]=[point[0]+x,point[1]+y]
            s.update(view_bounds=[[x,y,0],[x+w,y+height,0]],view_gap=view_gap(s["type"],target,views))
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
            if not math.isfinite(float(s["offset_mm"])) or abs(float(s["offset_mm"]))<1e-6:
                raise ValueError("斜向尺寸偏置 offset_mm 须为非零有限毫米值。")
            if s.get("placement")=="inside":
                raise ValueError("斜向尺寸须外标；内孔的宽高可用 x/y 量取，由外轮廓引出。")
        elif s["type"] not in ("diameter","radius"):
            raise ValueError(f"不支持的原生尺寸类型 {s['type']}")
        if s["type"] in ("x","y","aligned") and "view_bounds" not in s:
            for v in views:
                if v["view"]=="isometric":
                    continue
                x,y=v["origin_mm"]
                w,height=v["size_mm"]
                if all(x-1.e-5<=s[p][0]<=x+w+1.e-5 and y-1.e-5<=s[p][1]<=y+height+1.e-5
                       for p in ("p1","p2")):
                    s["view_bounds"]=[[x,y,0],[x+w,y+height,0]]
                    if s["type"] in ("x","y"):
                        s["view_gap"]=view_gap(s["type"],v,views)
                    break
    manual_datums={(s["opening_id"],s["feature"]) for s in specs if "opening_id" in s
                   and s.get("feature") in ("opening_x_clearance","opening_y_clearance")}
    candidates=specs+[dict(s) for s in features if (s.get("opening_id"),s.get("feature")) not in manual_datums]
    overall=[]
    if flat:
        x0,y0,x1,y1=ext.extmin.x,ext.extmin.y,ext.extmax.x,ext.extmax.y
        overall=[dict(type="x",p1=(x0,y0),p2=(x1,y0),feature="overall_width"),
                 dict(type="y",p1=(x1,y0),p2=(x1,y1),feature="overall_height")]
        if views:
            front=next(v for v in views if v["view"]=="front")
            for s in (*candidates,*overall):
                if s["type"] in ("x","y") and "view_bounds" not in s:
                    s["view_bounds"]=[[x0,y0,0],[x1,y1,0]]
                    s["view_gap"]=view_gap(s["type"],front,views)
    seen={axis_key(s) for s in overall}
    specs=[]
    for s in candidates:
        if s["type"] in ("diameter","radius"):
            center=Vec2(s["center"])
            radius=s.get("radius")
            kind="CIRCLE" if s["type"]=="diameter" else "ARC"
            curves=[e for e in geometry if e.dxftype()==kind
                    and Vec2(e.ocs().to_wcs(e.dxf.center)).distance(center)<1.e-5
                    and (radius is None or abs(float(radius)-e.dxf.radius)<1.e-5)
                    and (kind=="CIRCLE" or arc_angle(e,s.get("angle")) is not None)]
            if len(curves)!=1:
                raise ValueError("直径或半径尺寸的中心、半径和方向未唯一对应到本件的实际圆或圆弧。")
            s["curve"]=curves[0]
        key=axis_key(s)
        if s["type"] in ("x","y"):
            # Former in-hole widths and edge offsets share the same exterior
            # dimension when their measured interval and projection coincide.
            key=axis_key({**s,"placement":"outside","opening_id":""})
        if key not in seen:
            specs.append(s)
            seen.add(key)
    specs.extend(overall)
    attr = {"layer":"DIM","color":1}
    for definition in specs:
        dtype = definition["type"]
        details.append(definition.get("feature","manual"))
        if dtype=="aligned":
            a,b=Vec2(definition["p1"]),Vec2(definition["p2"])
            offset=float(definition["offset_mm"])
            if a.distance(b)<1e-6 or not math.isfinite(offset) or abs(offset)<1e-6:
                raise ValueError("斜向标注的两端须不同，偏置 offset_mm 须为非零有限毫米值。")
            local=definition.get("view_bounds")
            region=BoundingBox(local) if local else ext
            offset,side=aligned_offset(a,b,offset,region,h)
            tangent=(b-a).normalize()
            normal=tangent.orthogonal()
            outward=normal if offset>0 else -normal
            p,q=(outer_witness_anchor(geometry,region,p,tangent,outward) for p in (a,b))
            # At unequal outline depths the Euclidean distance of the projected
            # witnesses differs from the feature length. A rotated native DIM
            # measures their component on the original measurement axis exactly.
            d=space.add_linear_dim(a+normal*offset,p,q,angle=tangent.angle_deg,
                                   dimstyle="Standard",override=dimension_style(h),dxfattribs=attr)
            if abs((q-p).dot(normal))<1.e-7:
                d.dimension.dxf.dimtype=(d.dimension.dxf.dimtype & ~15) | 1
            result.append(finish_dimension(d,h))
            placements.append(side)
            continue
        if dtype=="radius":
            arc=definition["curve"]
            hole=next((hole for hole in openings if arc in hole["edges"]),None)
            if definition.get("placement")=="inside" and not hole:
                raise ValueError("内部半径尺寸须取自闭合内孔的圆弧。")
            try:
                radial = local_radius_dimension(space, arc, definition.get("angle"),
                             hole if definition.get("placement") != "outside" else None, geometry, result, h)
            except RadiusClearanceError:
                for dimension in result:
                    discard_dimension(space,dimension)
                raise
            result.append(radial)
            placements.append("near_arc")
            continue
        if dtype == "diameter":
            center = Vec2(definition["center"])
            circle=definition["curve"]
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
        side = "bottom" if dtype=="x" else "right"
        chain=definition.get("chain")
        row = definition.get("row",chains.get(chain,used[side]+1))
        if not isinstance(row,int) or row<1:
            raise ValueError("尺寸层级 row 须为从 1 开始的整数。")
        axis=0 if dtype=="x" else 1
        lo,hi=sorted((definition["p1"][axis],definition["p2"][axis]))
        lanes=occupied.setdefault((side,str(definition.get("view_bounds",""))),{})
        while any(min(hi,b)-max(lo,a)>1.e-5 for a,b in lanes.get(row,())):
            row+=1
        lanes.setdefault(row,[]).append((lo,hi))
        used[side]=max(used[side],row)
        if chain:
            chains[chain]=row
        local=definition.get("view_bounds")
        dim_bounds=BoundingBox(local) if local else ext
        edge=None
        if definition.get("view_gap") is not None:
            spacing=min(3.8*h*row,.68*definition["view_gap"])
            edge=dim_bounds.extmin.y-spacing if dtype=="x" else dim_bounds.extmax.x+spacing
        tangent,outward=((1,0),(0,-1)) if dtype=="x" else ((0,1),(1,0))
        p1,p2=(outer_witness_anchor(geometry,dim_bounds,definition[k],tangent,outward) for k in ("p1","p2"))
        if native_hinges or definition.get("feature","").startswith(("opening_","slot_")):
            linear_layout[len(result)] = (p1,p2,dtype,side,row,dim_bounds,edge)
        result.append(linear(space,p1,p2,dtype,side,row,dim_bounds,h,geometry,edge,places=places))
        placements.append(side)
    # Closely spaced slots can force adjacent dimension labels outside their
    # own interval. Re-render conflicting linear dimensions on the same side,
    # testing the actual generated text and witnesses before accepting a move.
    def conflicts(dims):
        labels = label_overlap(dims)
        lines = dimension_line_collisions(dims,geometry,h)
        affected = {handle for pair in labels for handle in pair}
        affected.update(item["dimension"] for item in lines)
        return len(labels)+sum(len(item["intersecting_entities"]) for item in lines),affected
    score, affected = conflicts(result) if linear_layout else (0,set())
    for i, (p1,p2,dtype,side,row,bounds,edge) in linear_layout.items():
        if not score or result[i].dxf.handle not in affected:
            continue
        current = result[i]
        is_x = dtype=="x"
        base = edge if edge is not None else (bounds.extmin.y-3.8*h*row if is_x else bounds.extmax.x+3.8*h*row)
        interval = abs((p2.x-p1.x) if is_x else (p2.y-p1.y))
        shift = interval/2 + h*(1+.42*len(fmt(interval,places)))
        for lanes,offset in ((0,-shift),(0,shift),(1,None),(2,None),(1,-shift),(1,shift)):
            candidate = linear(space,p1,p2,dtype,side,row,bounds,h,geometry,
                               base+(-1 if is_x else 1)*lanes*2*h,offset,places=places)
            result[i] = candidate
            trial, new_affected = conflicts(result)
            if trial<score:
                discard_dimension(space,current)
                current = candidate
                score,affected = trial,new_affected
                if candidate.dxf.handle not in affected:
                    break
            else:
                result[i] = current
                discard_dimension(space,candidate)
    return result, details, placements


def view_gap(axis_type,view,views):
    x,y=view["origin_mm"]
    w,h=view["size_mm"]
    gaps=[]
    for other in views:
        ox,oy=other["origin_mm"]
        ow,oh=other["size_mm"]
        if axis_type=="x" and min(x+w,ox+ow)>max(x,ox) and oy+oh<y:
            gaps.append(y-(oy+oh))
        if axis_type=="y" and min(y+h,oy+oh)>max(y,oy) and ox>x+w:
            gaps.append(ox-(x+w))
    return min(gaps,default=None)


def projection_dimensions(part, geometry, names):
    """Measure individual visible projections; view origins are sheet positions, not measurements."""
    result=[]
    view_names={v.get("view","").lower() for v in part.get("views",[])}
    full_spans={}
    sections=[]
    for view in part.get("views",[]):
        name=view.get("view","").lower()
        axes={"front":[(0,"bottom","width"),(1,"right","height")],
              "right":[(0,"bottom","depth")],
              "section":[(0,"bottom","width"),(1,"right","height")],
              "top":[] if "right" in view_names else [(1,"right","depth")]}.get(name,[])
        if part.get("part_category")=="pallet":
            if name=="front":
                axes=[(0,"bottom","width")]
            elif name=="right":
                # Keep the pallet's overall height on the outside of its large
                # right view; the corridor remains open for fork clearances.
                axes=[(0,"bottom","depth"),(1,"right","height")]
        if not axes:
            continue
        if part.get("profile_front") and name=="front":
            # The real machining outline supplies both front dimensions and
            # any hole/slot features using the owner's original local datums.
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
            spec={"type":"xy"[axis],"p1":list(p1),"p2":list(p2),"side":side,"row":1,"view_gap":view_gap("xy"[axis],view,part.get("views",[])),
                  "view_bounds":[[x,y,0],[x+w,y+h,0]],"feature":f"view_{name}_{term}"}
            if name=="section":
                # A section is contained in the solid. If it spans the complete
                # extent on the same model axis, both datums are already shown.
                directions={"x":"yz","y":"xz","z":"xy"}.get(view.get("axis"),"??")
                sections.append((directions[axis],hi-lo,spec))
            else:
                directions={"front":"xz","right":"yz","top":"xy"}[name]
                full_spans[directions[axis]]=hi-lo
                result.append(spec)
    result.extend(spec for direction,width,spec in sections if
                  direction not in full_spans or abs(width-full_spans[direction])>1e-5)
    return result


def part_specification(part, spec, method, ext):
    def dimensions(values, count):
        if (not isinstance(values,(tuple,list)) or len(values)!=count or
                any(type(v) not in (float,int) or not math.isfinite(v) or v<=0 for v in values)):
            raise ValueError(f"规格须为 {count} 个正数，单位 mm。")
        return list(values)

    if spec.get("formed_size_mm") is not None:
        return dimensions(spec["formed_size_mm"],3), "工单指定的成型规格"
    formed = part.get("formed_size_mm") or part.get("outside_mm")
    if formed:
        a,b,h = dimensions(formed,3)
        return [max(a,b),min(a,b),h], part.get("formed_size_basis","实测成型外尺寸")
    if method in ("views","projection","section"):
        views = {v["view"]:v["size_mm"] for v in part.get("views",[]) if "size_mm" in v}
        if "front" in views and "top" in views:
            a,b,h = dimensions([views["front"][0],views["top"][1],views["front"][1]],3)
            return [max(a,b),min(a,b),h], "成型三视图的水平长宽与竖直高度"
    elif method=="profile":
        return dimensions(part.get("blank_size_mm") or [ext.size.x,ext.size.y],2), "平面加工轮廓长宽"
    return [], "缺少成型长宽高"


def sheet_notes(part, spec, method, sizes):
    process = []
    if method=="sleeve" and "seam_side" in part:
        side = "左" if part["seam_side"]=="left" else "右"
        construction = "两片接" if part["pieces_per_instance"]==2 else "一片成型"
        process.append(f"{construction}，每片{side}钉条")
        if part.get("stock_warning"):
            process.append(part["stock_warning"])
    if part.get("trial_only") and part.get("trial_basis"):
        process.append("试样展开依据："+part["trial_basis"])
    elif part.get("production_status")=="review" and not part.get("trial_only"):
        process.append("模型尺寸，生产待核")
    if part.get("slot_source")=="local_default":
        process.append("开槽宽 "+fmt(part["slot_mm"],places=5)+" mm（本机默认）")
    if part.get("production_status")=="calculated" or part.get("trial_only"):
        process.extend(part.get("machine_hold_reasons",[]))
    stock=spec.get("machine_size_mm",part.get("machine_size_mm"))
    layout=spec.get("machine_layout",part.get("machine_layout"))
    if stock is not None:
        if (not isinstance(stock,(list,tuple)) or len(stock)!=2 or
                any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in stock)):
            raise ValueError("上机尺寸须为工艺资料给出的两个正数，单位 mm。")
        if layout is not None and (not isinstance(layout,str) or not re.fullmatch(r"[1-9][0-9]*[:：][1-9][0-9]*",layout)):
            raise ValueError("拼版标记按工艺单填写，例如 1:2。")
        process.append("上机尺寸："+size_text(stock)+(f"（{layout}）" if layout else ""))
    elif layout is not None:
        raise ValueError("有拼版标记时须同时提供上机尺寸。")
    th = part.get("thickness_mm") or part.get("wall_mm")
    material = spec.get("material") or part.get("material") or ""
    if th and material:
        material += "，厚 " + fmt(th) + " mm"
    elif th and len(sizes)==2:
        process.append("实测厚度 " + fmt(th) + " mm")
    qty = part.get("quantity",spec.get("quantity"))
    name = spec.get("name") or part.get("name") or part["id"]
    notes = as_lines(spec.get("notes", part.get("notes")))
    quantity_text = str(qty) if qty is not None else "待填写"
    if method=="sleeve" and part.get("seam_side"):
        quantity_text += " 片/套"
    rows = ["品名："+name, "规格："+size_text(sizes), "材质："+material, "数量："+quantity_text]
    if process:
        rows.extend(["工艺："+process[0],*process[1:]])
    return [*rows, "备注："+"\n".join(notes)]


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
    inputs=data(geometry_report)
    if inputs.get("geometry_dxf_sha256"):
        with open(geometry_dxf,"rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest()!=inputs["geometry_dxf_sha256"]:
                raise ValueError("分件 DXF 与几何报告的 SHA-256 不一致，请使用本单从原始模型提取的文件。")
    report, _ = draft_sheets_with_readback(ezdxf.readfile(geometry_dxf),inputs,job,out_dxf)
    return report


def draft_sheets_with_readback(source, geometry_report, job, out_dxf):
    """Draft from an opened geometry drawing and return the verified output document."""
    report, job = data(geometry_report),data(job)
    if report.get("step_sha256") and job.get("step_sha256") and str(job["step_sha256"]).lower()!=report["step_sha256"]:
        raise ValueError("作业单与分件几何的 STEP 哈希不一致，请核对原始模型版本。")
    if source.units!=4 or str(report.get("units","mm")).lower()!="mm":
        raise ValueError("几何图和报告均须以毫米为单位。")
    title_values = effective_title_values(job)
    doc,sheets = compose_sheets(source,report,job,title_values)
    # Balancing the model frames can enlarge the border around a small part.
    # Redraw its native dimensions at that frame's scale, keeping witness
    # points and measurements tied to the original part. The STEP is read once.
    minimum_heights = {}
    for sheet in sheets:
        target = min(5.,sheet["dimension_target_paper_mm"])
        if sheet["dimension_paper_height_mm"] < target*.95 and sheet["dimension_values_mm"]:
            frame = sheet["frame_mm"]
            # Extremely small details in a mixed-size set still need room for
            # their actual geometry, as well as a legible zoomed print layout.
            span = max(abs(v) for v in sheet["dimension_values_mm"])
            minimum = min(target*(frame[3]-frame[1])/210.,span/8.)
            if minimum > 1.05*sheet["dimension_text_height_mm"]:
                minimum_heights[sheet["id"]] = minimum
    if minimum_heights:
        # Seed the second pass with the proven model-space sizes. Unaffected
        # pages usually finish in a single render.
        previous = {s["id"]:s for s in sheets}
        doc,sheets = compose_sheets(source,report,job,title_values,minimum_heights,previous)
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
    return {"units":"mm","sheets":sheets,"production_release":False,"native_dimensions":expected}, reopened


def compose_sheets(source,report,job,title_values,minimum_heights=None,previous=None):
    doc = ezdxf.new("R2013")
    doc.units = 4
    doc.header["$MEASUREMENT"]=1
    for name, width in (("SHEET_TEXT", 1.), ("SHEET_DIM_TEXT", .667)):
        style = doc.styles.new(name, dxfattribs={"font":"simsun.ttc", "width":width})
        # The reference DWG uses Windows GB2312_CHARSET (134) and VARIABLE_PITCH (2).
        # ezdxf's default set_extended_font_data() writes a western charset (34).
        style.set_xdata("ACAD", [(1000, "宋体"), (1071, (134 << 8) | 2)])
    doc.linetypes.new("SHEET_DASH",dxfattribs={"description":"Dashed","pattern":[4,2.8,-1.2]})
    for name, aci in [("FRAME",7),("TITLE_VALUES",7),("DIM",1),("INFO",7)]:
        doc.layers.new(name,dxfattribs={"color":aci})
    specs = {str(p.get("id",f"P{n}")):p for n,p in enumerate(job.get("parts",[]),1)}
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
        spec = dict(specs.get(part.get("source_job_id",key),{}))
        if "source_solids" in part and "solid_indices" in spec and part["source_solids"]!=spec["solid_indices"]:
            raise ValueError(f"{key} 的作业单实体编号与本次几何来源不一致。")
        method = part.get("method") or part.get("kind","profile")
        flat = method not in ("views","projection","section")
        prefix = part.get("layer_prefix") or key
        names = part.get("layers") or {s:prefix+"_"+s for s in ("CUT","FOLD","VIEW","HIDDEN","SECTION","NOTES")}
        names = {r.upper():n for r,n in names.items()}
        production_geometry = part.get("production_status")=="calculated" or (part.get("trial_only") and bool(part.get("production_mm")))
        if production_geometry:
            spec.update(name=part["name"],method=method)
            spec.pop("formed_review_only",None)
            kind = part.get("production_kind")
            if kind:
                spec["part_type"] = "cap" if kind.endswith("_cap") else "sleeve" if kind=="sleeve" else "box"
            if "corrugated" in part:
                spec.setdefault("corrugated",part["corrugated"])
            if spec.get("notes") in ("成型视图。模型未给出本件经核对的平展。","成型审图，需同一箱体的原生平展状态核对展开。"):
                spec["notes"]=""
            if method in ("native_carton","carton_blank","sleeve"):
                from auto_carton import _dimensions
                spec["dimensions"] = _dimensions(source.modelspace(),names["CUT"],names["FOLD"])
            elif method=="cap":
                spec.pop("dimensions",None)
        if method=="native_carton" and (part.get("added_flap_slots") or part.get("tail_rounding")):
            if not production_geometry:
                from auto_carton import _dimensions
                spec["dimensions"] = _dimensions(source.modelspace(),names["CUT"],names["FOLD"])
            if part.get("added_flap_slots"):
                spec["auto_feature_dimensions"]=True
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
                if role=="NOTES" and e.dxftype() in ("TEXT","MTEXT") and e.plain_text().strip().upper() in VIEW_NAMES:
                    continue
                drawn.append(clone(space,e,names[role]))
        contour = [e for e in drawn if not flat or e.dxf.layer==names.get("CUT")]
        ext=bbox.extents(contour)
        if not ext.has_data or ext.size.x<1e-8 or ext.size.y<1e-8:
            raise ValueError(f"{key} 缺少可排版的二维几何。")
        h = max(2.5,min(23., max(ext.size.x,ext.size.y)/55))
        openings=internal_openings(contour) if flat else []
        if flat and "holes" in part and len(openings)!=part["holes"]:
            raise ValueError(f"{key} 工程图有 {len(openings)} 个闭合内切口，当前分件的来源几何有 {part['holes']} 个，请核对原模型或刀版。")
        if flat:
            features=[]
            cap_scores = method=="cap" and (production_geometry or part.get("trial_only") and part.get("slot_count")==4)
            if cap_scores:
                vertical = [e for e in groups["FOLD"] if e.dxftype()=="LINE" and abs(e.dxf.start.x-e.dxf.end.x)<1e-6]
                if len(vertical)!=2:
                    raise ValueError(f"{key} 生产盖缺少两条外翻边中心压线。")
                ends = [sorted((e.dxf.start,e.dxf.end),key=lambda p:p.y) for e in sorted(vertical,key=lambda e:e.dxf.start.x)]
                left,right = ends[0][0],ends[1][0]
                corner0,corner1 = ext.extmin,ext.extmax
                spec["dimensions"] = [
                    dict(type="x",p1=tuple(left.vec2),p2=tuple(right.vec2),row=1),
                    dict(type="x",p1=tuple(corner0.vec2),p2=tuple(left.vec2),row=1),
                    dict(type="y",p1=tuple(right.vec2),p2=tuple(ends[1][1].vec2),row=1)]
                if abs((corner1.x-right.x)-(left.x-corner0.x))>1e-6:
                    spec["dimensions"].append(dict(type="x",p1=tuple(right.vec2),p2=tuple(corner1.vec2),row=1))
            if spec.get("auto_feature_dimensions",True) or cap_scores:
                folds=[e for e in drawn if e.dxf.layer==names.get("FOLD")]
                panel_dimensions = (spec.get("dimensions",[]) if method in ("carton_blank","native_carton")
                                    and (production_geometry or part.get("added_flap_slots")) else [])
                extra=derived(drawn,names.get("CUT"),names.get("FOLD"),ext,openings,carton_dimensions=panel_dimensions)
                if spec.get("dimensions") and ((method=="native_carton" and spec.get("model_review")) or production_geometry):
                    # The native wall/flap intervals already locate the modeled
                    # hinges. Cross-panel pitch chains add redundant dimensions.
                    extra=[d for d in extra if d.get("feature")!="fold_position"]
                if cap_scores:
                    # Locate scores by their centre lines. One slot width plus the
                    # centre spacing already determines the clear gap and margins.
                    slot_width = next((d for d in extra if d.get("feature")=="slot_width"), None)
                    extra = [slot_width] if slot_width else []
                features=opening_dimensions(openings,folds)+extra
            if part.get("slot_dimensions"):
                measured_widths={round(abs(d["p2"][0]-d["p1"][0]),5) for d in part["slot_dimensions"]}
                features=[d for d in features if not (d.get("feature")=="slot_width" and d["type"]=="x"
                          and round(abs(d["p2"][0]-d["p1"][0]),5) in measured_widths)]
                features.extend(part["slot_dimensions"])
            if part.get("profile_front"):
                features.extend(projection_dimensions(part,drawn,names))
        else:
            features = projection_dimensions(part,drawn,names)
        part_warnings = as_lines(part.get("warnings"))
        if checks["cut_nodes_with_degree_other_than_two"]:
            part_warnings.append("刀线存在开口或分叉节点，需复核轮廓。")
        if method in ("sleeve","cap") and not (part.get("trial_only") or production_geometry or
                                               part.get("template_confirmed") and part.get("compensation_recorded")):
            part_warnings.append("名义展开，折压补偿及接头工艺待核。")
        view_labels=[]
        view_tops=[]
        category=part_category({**part, **spec})
        for view in part.get("views",[]):
            if view.get("view")=="section" and "offset_from_min_mm" in view and not groups.get("NOTES"):
                vx,vy=view["origin_mm"]; vw,vh=view["size_mm"]
                datum={"x":"左端","y":"前端","z":"底面"}[view["axis"]]
                labelname=f"剖视（距{datum} {fmt(view['offset_from_min_mm'])} mm）"
                view_labels.append(plain_text(space,labelname,(vx+vw/2,vy+vh+h*.33),h*.65,"INFO",TextEntityAlignment.CENTER))
                view_tops.append(vy+vh)
        prior = previous.get(key,{}) if previous else {}
        paper_text=prior.get("dimension_target_paper_mm",6.5)
        dim_h=prior.get("dimension_text_height_mm",1.55*h)
        gaps=[v["view_gap"] for v in features if v.get("view_gap") is not None]
        height_cap=math.inf
        clear_height=0.
        dimension_geometry=[e for e in drawn if e.dxf.layer!=names.get("ISO")]
        # Geometry and note text stay fixed while trying different heights for labels.
        outline_bounds=bbox.extents(drawn)
        sizes,size_basis=part_specification(part,spec,method,ext)
        if not sizes:
            part_warnings.append("成型规格缺少完整的长宽高。")
        rows,note_width,note_height,note_extent=note_layout(sheet_notes(part,spec,method,sizes))
        # Keep an unresolved dense sheet readable when none of the attempted
        # sizes removes the conflict; the collision remains in its report.
        height_floor = 3.5*max(outline_bounds.size.x/(297-28-7-note_width),outline_bounds.size.y/(196-47))
        for attempt in range(12):
            if category in ("pallet","epe"):
                for label, top in zip(view_labels,view_tops):
                    label.dxf.height = dim_h*2.5/paper_text
                    anchor = label.dxf.align_point
                    label.set_placement((anchor.x,top+.9*label.dxf.height),align=TextEntityAlignment.CENTER)
            try:
                dims,sources,placements=add_dimensions(space,spec.get("dimensions",[]),dimension_geometry,ext,dim_h,flat,features,openings,part.get("views",[]),
                                                       native_hinges=method=="native_carton" and spec.get("model_review") is True,
                                                       places=5 if production_geometry or part.get("trial_only") else 1)
            except RadiusClearanceError:
                # A larger numeral may fail in an arc pocket even though its
                # previously rendered size fits. Keep all original dimensions.
                height_cap=min(height_cap,clear_height or dim_h)
                if attempt==11 or (not clear_height and dim_h<=height_floor):
                    raise
                dim_h=clear_height or max(height_floor,dim_h*.75)
                continue
            # Sparse sheets can use taller numerals than tightly dimensioned
            # blanks. Use the count after suppressing duplicate dimensions.
            paper_text=max(5.,6.5-max(0,len(dims)-2)/6.)
            collisions=label_overlap(dims)
            line_conflicts=dimension_line_collisions(dims,drawn,dim_h)
            warnings=list(part_warnings)
            if collisions:
                warnings.append("存在尺寸文字重叠，需调整标注层级。")
            if line_conflicts:
                warnings.append("有尺寸文字与图线相交，需复核标注位置。")
            body=bbox.extents(view_labels+dims)
            body.extend(outline_bounds)
            # Paper margins are 14 mm; keep the figure above the title (top at
            # 40 mm) and a 7 mm corridor between the figure and its note.
            scale=max(body.size.x/(297-28-7-note_width), body.size.y/(196-47),30*h/210)
            height=210*scale
            if collisions or line_conflicts:
                height_cap=min(height_cap,dim_h)
                if gaps:
                    height_cap=min(height_cap,.35*min(gaps))
            else:
                clear_height=max(clear_height,dim_h)
            desired=max(paper_text*scale,(minimum_heights or {}).get(key,0.))
            if desired>=height_cap:
                desired=(clear_height+height_cap)/2 if clear_height<height_cap else clear_height
            desired=max(desired,min(height_floor,dim_h))
            converged=abs(dim_h-desired)<.025*scale
            if (converged or attempt>=10) and (collisions or line_conflicts) and clear_height:
                desired=clear_height
                converged=False
            if converged or attempt==11 or (prior and key not in minimum_heights):
                break
            for d in dims:
                discard_dimension(space,d)
            dim_h=desired
        marks,mark_report=add_flute_mark(space,part,spec,names,drawn,dims,h)
        drawn+=view_labels+dims+marks
        width=297*scale
        dx=x+14*scale-body.extmin.x
        dy=47*scale-body.extmin.y
        transform=Matrix44.translate(dx,dy,0)
        for e in drawn:
            e.transform(transform)
        anchor=(body.extmax.x+dx+7*scale, max(body.extmax.y+dy,(47+note_extent)*scale))
        note=space.add_mtext(note_text(rows), dxfattribs={
            "layer":"INFO","color":7,"style":"SHEET_DIM_TEXT","insert":anchor,"attachment_point":1,
            "width":note_width*scale,"char_height":note_height*scale,
            "line_spacing_style":2,"line_spacing_factor":1.0})
        title=draw_frame(space,x,width,height,bool(job.get("title_labels",True)),title_values,
                         len(sheets)+1,len(report["parts"]))
        sheets.append({"id":key,"method":method,"part_category":category,
            "specification_mm":sizes,"specification_basis":size_basis,
            "source_solids":part.get("source_solids",[]),
            **({"cut_openings":[{"bounds_mm":[o["bounds"].extmin.x, o["bounds"].extmin.y,
                                             o["bounds"].extmax.x, o["bounds"].extmax.y]} for o in openings]}
               if flat else {}),
            "frame_mm":[x,0,x+width,height],"title_mm":title,"translation_mm":[dx,dy],
            "dimension_values_mm":[d.get_measurement() for d in dims],"node_check":checks,
            "dimension_sources":sources,"dimension_placements":placements,"flute_mark":mark_report,
            "note_block":{"handle":note.dxf.handle,"paper_height_mm":note_height,"paper_width_mm":note_width,
                          "rows":len(rows)},
            "dimension_text_height_mm":dim_h,"dimension_paper_height_mm":dim_h*210./height,
            "dimension_target_paper_mm":paper_text,
            "dimension_text_collisions":collisions,"dimension_line_collisions":line_conflicts,"warnings":warnings})
        if "pallet_bom" in part:
            sheets[-1]["pallet_bom"]=part["pallet_bom"]
        x+=width+max(height*.06,10)
    if not sheets:
        raise ValueError("没有可排版的分件。")
    sheets = reframe_sheets(doc,sheets,minimum_frame_mm=job.get("minimum_frame_mm"))
    return doc,sheets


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
