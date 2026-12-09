"""Apply local manufacturing sizes to directly measured walls, flaps and cutouts."""
from bisect import bisect_right
from collections import defaultdict
import re

import cadquery as cq

from production_sizes import calculate_production, rounded_tail


TOL = 1e-5


def _plate(body):
    planar = [face for face in body.Faces() if face.geomType() == "PLANE"]
    if not planar:
        raise ValueError("原生板件缺少可核对的平行大面。")
    broad = max(planar, key=lambda f:f.Area())
    normal = broad.normalAt()
    levels = sorted(f.Center().dot(normal) for f in planar
                    if f.Area() >= broad.Area() * .4 and abs(f.normalAt().dot(normal)) > 1-1e-8)
    if len(levels) < 2 or levels[-1]-levels[0] <= TOL:
        raise ValueError("原生板件缺少成对内外大面。")
    return normal, levels[0], levels[-1]


def _shape(body):
    return body if isinstance(body,cq.Shape) else cq.Solid(body)


def _measure_enclosure(walls, closures=(), *, check_mates=False):
    groups = []
    for wall in walls:
        normal, low, high = _plate(wall)
        for axis, spans in groups:
            if abs(normal.dot(axis)) > 1-1e-7:
                near, far = (low, high) if normal.dot(axis)>0 else (-high, -low)
                spans.append((near, far, wall))
                break
        else:
            groups.append((normal,[(low, high, wall)]))
    if len(groups)!=2 or abs(groups[0][0].dot(groups[1][0]))>1e-6:
        raise ValueError("成型箱缺少两对相向且垂直的内壁。")
    clear = []
    for axis, spans in groups:
        if len(spans)!=2:
            raise ValueError("相对侧壁数量不明确。")
        near, far = sorted(spans, key=lambda s:s[0])
        clear.append(far[0]-near[1])
    up=groups[0][0].cross(groups[1][0]).normalized()
    if check_mates:
        # A pair of unrelated L-shaped blanks can also have perpendicular
        # normals. Each wall must actually reach both transverse walls, and
        # the opposite walls must occupy the same height interval.
        margin = 2 * max(high-low for _, spans in groups for low, high, _ in spans) + TOL
        heights = []
        for i, (_, spans) in enumerate(groups):
            transverse, others = groups[1-i]
            centres = sorted((lo+hi)/2 for lo, hi, _ in others)
            for _, _, wall in spans:
                vertices = [v.Center() for v in wall.Vertices()]
                lateral = [v.dot(transverse) for v in vertices]
                if any(abs(bound-expected)>margin for bound,expected in
                       zip((min(lateral),max(lateral)),centres)):
                    raise ValueError("两片围框在装配内的端部未围合。")
                levels = [v.dot(up) for v in vertices]
                heights.append((min(levels),max(levels)))
        if any(max(levels)-min(levels)>margin for levels in zip(*heights)):
            raise ValueError("配对箱壁不在同一高度范围。")
    limits = [v.Center().dot(up) for wall in walls for v in wall.Vertices()]
    mid = (min(limits)+max(limits))*.5
    floor, ceiling = [], []
    for plate in closures:
        normal, lo, hi = _plate(plate)
        if abs(normal.dot(up)) < 1-1e-7:
            raise ValueError("箱体成型态摇盖未闭合，无法量取成箱净高。")
        if normal.dot(up)<0:
            lo,hi=-hi,-lo
        (floor if hi<mid else ceiling).append(hi if hi<mid else lo)
    height=min(ceiling,default=max(limits))-max(floor,default=min(limits))
    if min(*clear,height)<=TOL:
        raise ValueError("成型内壁或摇盖间无有效净空。")
    return [max(clear),min(clear),height]


def measure_sleeve_pair(first_shapes, second_shapes):
    """Two independent L blanks: the terminal seam flap is the smallest sheet face."""
    try:
        walls=[]
        thickness=[]
        for half in [first_shapes,second_shapes]:
            if len(half)!=3:
                return None
            bodies=sorted((_shape(s) for s in half), key=lambda s:s.Volume())
            if bodies[0].Volume() >= bodies[1].Volume() * .5:
                return None
            from auto_carton import _connections
            linked = _connections(dict(enumerate(bodies)))
            if sorted(len(linked[i]) for i in range(3)) != [1,1,2] or len(linked[0]) != 1:
                return None
            plates = [_plate(body) for body in bodies]
            if abs(plates[1][0].dot(plates[2][0])) > 1e-6:
                return None
            thickness += [hi-lo for _,lo,hi in plates]
            walls.extend(bodies[1:])
        if max(thickness)-min(thickness)>TOL:
            return None
        return _measure_enclosure(walls, check_mates=True)
    except ValueError:
        return None


def _axis_map(face, axis, anchors, scores):
    """Stretch across unbroken sheet stock, leaving edge slots and notches rigid."""
    pos = 0 if axis=="x" else 1
    bounds=face.BoundingBox()
    marks={v.Center().toTuple()[pos] for v in face.Vertices()}
    marks.update(p[pos] for a,b in scores for p in (a,b))
    for hole in face.innerWires():
        extent=hole.BoundingBox()
        marks.update((extent.xmin,extent.xmax) if pos==0 else (extent.ymin,extent.ymax))
    breaks=[]
    for (a,new_a),(b,new_b) in zip(anchors,anchors[1:]):
        candidates=sorted({a,b,*[v for v in marks if a+TOL<v<b-TOL]})
        def clearance(gap):
            left,right=gap
            mid=(left+right)/2
            if pos==0:
                start,end=(mid,bounds.ymin-1,bounds.zmin),(mid,bounds.ymax+1,bounds.zmin)
            else:
                start,end=(bounds.xmin-1,mid,bounds.zmin),(bounds.xmax+1,mid,bounds.zmin)
            cut=cq.Edge.makeLine(cq.Vector(*start),cq.Vector(*end))
            material=sum(e.Length() for e in face.intersect(cut).Edges())
            return round(material,5),right-left
        gaps=[(u,v) for u,v in zip(candidates,candidates[1:]) if v-u>TOL]
        if not gaps:
            raise ValueError("局部工艺基准重合，无法保留原槽口。")
        if abs((new_b-new_a)-(b-a))<TOL or len(gaps)==1:
            left,right=gaps[0]
        else:
            left,right=max(gaps,key=clearance)
        if right-left + (new_b-new_a)-(b-a) <= TOL:
            raise ValueError("补偿量超过可调整的无槽板段。")
        breaks.append((left+right)/2)
    def map_value(value):
        old,new=anchors[bisect_right(breaks,value)]
        return new+value-old
    return map_value


def _moved_section(face, xmap, ymap, x_range, wall_range):
    def move(p):
        return cq.Vector(xmap(p.x),ymap(p.y),p.z)
    outer=[]
    for edge in face.outerWire().Edges():
        a,b=edge.startPoint(),edge.endPoint()
        c,d=move(a),move(b)
        if edge.geomType()=="LINE":
            if (abs(a.x-b.x)>TOL and abs(a.y-b.y)>TOL and
                    ((c-a)-(d-b)).Length>TOL):
                raise ValueError("斜刀边跨越伸缩区，无法保持原槽或倒角规格。")
            if c.sub(d).Length<=TOL or (d-c).dot(b-a)<=0:
                raise ValueError("补偿后有刀边消失或反向。")
            outer.append(cq.Edge.makeLine(c,d))
        else:
            displacement=c-a
            if any(((move(p)-p)-displacement).Length>TOL for p in [b,edge.positionAt(.5)]):
                raise ValueError("外缘曲线跨越伸缩区，需实际生产刀版。")
            outer.append(edge.translate(displacement))
    perimeter=cq.Wire.assembleEdges(outer)
    holes=[]
    for wire in face.innerWires():
        b=wire.BoundingBox()
        cx,cy = (b.xmin+b.xmax)/2,(b.ymin+b.ymax)/2
        def anchor_shift(center, extent, mapping):
            if abs(center-sum(extent)/2)<TOL:
                return (mapping(extent[0])+mapping(extent[1]))/2-center
            return mapping(center)-center
        dx=anchor_shift(cx,x_range,xmap)
        dy=anchor_shift(cy,wall_range,ymap)
        holes.append(wire.translate((dx,dy,0)))
    result=cq.Face.makeFromWires(perimeter,holes)
    if not result.isValid() or len(result.innerWires())!=len(holes):
        raise ValueError("调整后的开孔触边或原刀口轮廓失效。")
    return result


def _clip(face, a, b):
    bounds=face.BoundingBox()
    plane=cq.Workplane("XY",origin=((a+b)/2,(bounds.ymin+bounds.ymax)/2,bounds.zmin))
    clipped=face.intersect(cq.Face.makeFromWires(plane.rect(b-a,bounds.ylen+2).val())).Faces()
    if len(clipped)!=1:
        raise ValueError("单个箱壁区段未形成一块连通板料。")
    return clipped[0]


def _round_measured_tail(face, folds, clipped, xs, wall_range):
    """Adjust an observed end setback on a four-wall review blank, preserving the other panels."""
    start, end = xs[-2:]
    opposite = xs[3] - xs[2]
    before = end - start
    # STEP hinge coordinates and cut bounds may differ by a few micrometres.
    half_grid = round(before * 2) / 2
    if abs(before - half_grid) > TOL or opposite - before <= TOL:
        return None
    after = rounded_tail(opposite, opposite - half_grid)
    if abs(after - before) < TOL:
        return None
    tail = clipped[-1]
    mid = sum(wall_range) / 2
    if not any(edge.geomType()=="LINE" and abs(edge.BoundingBox().xmin-end)<TOL
               and edge.BoundingBox().ymin < mid < edge.BoundingBox().ymax
               for edge in tail.outerWire().Edges()):
        return None
    # A real free edge must bound the wall itself: a projecting flap cannot
    # establish the shortened wall length. Stretch clear stock inside this panel.
    creases = [(a,b) for a,b in folds if (a[0]+b[0])/2 > start+TOL]
    move_x = _axis_map(tail,"x",[(start,start),(end,start+after)],creases)
    transformed = _moved_section(tail,move_x,lambda y:y,(start,end),wall_range)
    union = transformed.fuse(*clipped[:-1]).clean().Faces()
    if (len(union)!=1 or not union[0].isValid() or len(union[0].innerWires())!=len(face.innerWires())
            or abs(union[0].BoundingBox().xmax-start-after)>TOL):
        raise ValueError("末段调整后的轮廓无法闭合或孔数有变。")
    def move(point):
        x,y = point
        return (move_x(x),y) if x>start+TOL else point
    new_folds = [(move(a),move(b)) for a,b in folds]
    return union[0],new_folds,dict(opposite_panel_mm=opposite,model_tail_mm=before,drawn_tail_mm=after,
                                  adjustment_mm=after-before,basis="model_setback_review")


def native_slots(face, folds, spec, family, *, verified=False):
    """Read flap throats on the actual outline. Fill only a proved, uncut butt joint."""
    from model_geometry import slot_width
    box = face.BoundingBox()
    vertical = sorted((a[0],min(a[1],b[1]),max(a[1],b[1])) for a,b in folds if abs(a[0]-b[0])<TOL)
    if len(vertical) not in (2,4):
        return face,folds,{}
    xs = [v[0] for v in vertical]+[box.xmax]
    hinges = defaultdict(list)
    for index,(a,b) in enumerate(folds):
        if abs(a[1]-b[1])<TOL:
            left,right = sorted((a[0],b[0]))
            col = bisect_right(xs,(left+right)/2)-1
            hinges[col].append((index,a[1],left,right))
    if not hinges:
        return face,folds,{}
    stock = face
    adjusted = list(folds)
    records = []
    width_datums = {}
    unresolved = 0
    vertices_y = [v.Center().y for v in face.outerWire().Vertices()]
    side_edges = [e.BoundingBox() for e in face.outerWire().Edges() if e.geomType()=="LINE"]
    standard = spec.get("production_kind") in ("half_box","full_box") or re.search(
        r"\bfefco[ -]*020[013]\b",str(family),re.I)
    process = spec.get("process") or {}
    new_slots_allowed = standard and not verified
    for col,(x,y0,y1) in enumerate(vertical[1:],1):
        for sign,wall_end,outer in ((-1,y0,box.ymin),(1,y1,box.ymax)):
            def at_end(hinge):
                return sign*(hinge[1]-(y0+y1)/2)>TOL
            a_end = [h for h in hinges[col-1] if at_end(h)]
            b_end = [h for h in hinges[col] if at_end(h)]
            if not a_end and not b_end:
                continue
            if len(a_end)!=1 or len(b_end)!=1:
                unresolved += 1
                continue
            i,ya,_,left = a_end[0]
            j,yb,right,_ = b_end[0]
            # Inspect the first constant-topology band beyond both flap hinges.
            # Two straight parallel knife edges are needed for a measured throat.
            root = max((ya,yb),key=lambda y:sign*y)
            levels = [y for y in vertices_y if sign*(y-root)>TOL]
            if not levels:
                unresolved += 1
                continue
            probe = (root+min(levels,key=lambda y:sign*y))/2
            z = box.zmin
            section = cq.Edge.makeLine(cq.Vector(xs[col-1],probe,z),cq.Vector(xs[col+1],probe,z))
            material = sorted((e.BoundingBox().xmin,e.BoundingBox().xmax) for e in face.intersect(section).Edges())
            throat = next(((hi,lo) for (_,hi),(lo,_) in zip(material,material[1:])
                           if hi<=x+TOL and lo>=x-TOL and lo-hi>TOL),None)
            if throat:
                if all(any(edge.xlen<TOL and abs(edge.xmin-u)<TOL and edge.ymin<probe<edge.ymax
                           for edge in side_edges) for u in throat):
                    width = round(throat[1]-throat[0],5)
                    records.append(("verified_drawing" if verified else "model_flat",width))
                    width_datums.setdefault(width,(throat[0],throat[1],probe))
                else:
                    unresolved += 1
                continue
            # Each flap must have its own horizontal score ending on the same
            # vertical score. A step, an existing notch or offset has priority.
            if not new_slots_allowed or max(abs(left-x),abs(right-x),abs(ya-yb),abs(ya-wall_end))>TOL:
                unresolved += 1
                continue
            width,source = slot_width(process,spec.get("_default_slot_mm"),min(x-xs[col-1],xs[col+1]-x))
            if width is None:
                unresolved += 1
                continue
            plane = cq.Workplane("XY",origin=(x,(outer+root)/2,z))
            opening = cq.Face.makeFromWires(plane.rect(width,abs(outer-root)).val())
            # A full strip of stock to the outer cut proves that no hole, bevel
            # or shorter flap will be overwritten by the rectangular punch.
            if abs(stock.intersect(opening).Area()-opening.Area())>max(1e-5,opening.Area()*1e-9):
                unresolved += 1
                continue
            remaining = stock.cut(opening).clean().Faces()
            if len(remaining)!=1 or not remaining[0].isValid() or len(remaining[0].innerWires())!=len(stock.innerWires()):
                unresolved += 1
                continue
            stock = remaining[0]
            for index,new_end in ((i,x-width/2),(j,x+width/2)):
                a,b = adjusted[index]
                adjusted[index]=((new_end,a[1]),b) if abs(a[0]-x)<TOL else (a,(new_end,b[1]))
            records.append((source,width))
            width_datums.setdefault(width,(x-width/2,x+width/2,probe))
    if not records and not unresolved:
        return stock,adjusted,{}
    sources = {source for source,_ in records}
    widths = sorted({w for _,w in records})
    info = {"slot_source":next(iter(sources)) if len(sources)==1 else "mixed" if sources else "review",
            "slot_count":len(records),"slot_widths_mm":widths}
    info["slot_dimensions"]=[dict(type="x",feature="slot_width",p1=[lo-box.xmin,y-box.ymin],
                                  p2=[hi-box.xmin,y-box.ymin],row=1) for lo,hi,y in width_datums.values()]
    if sources.intersection(("local_default","work_order")):
        info["added_flap_slots"]=True
    if len(widths)==1:
        info["slot_mm"]=widths[0]
    if len(sources)>1:
        info["slot_details"]=[dict(source=s,width_mm=w) for s,w in records]
    holds=[]
    if unresolved:
        info["unresolved_slot_locations"]=unresolved
        if not verified:
            holds.append("部分相邻摇盖的槽型或槽底折位未能唯一核定，请对照本件生产刀版。")
    if process.get("slot_mm") is not None and any(s=="model_flat" and abs(w-float(process["slot_mm"]))>TOL for s,w in records):
        holds.append("原生平展实测槽宽与本单指定值不一致，已保留原形，请核对适用版次。")
    if holds:
        info["machine_hold_reasons"]=holds
    return stock,adjusted,info


def reshape_native(face, folds, sections, folded, spec, family, thickness):
    """Return one XY face, crease list and size summary per manufactured blank."""
    box=face.BoundingBox()
    vertical=sorted([(a[0],a[1],b[1]) for a,b in folds if abs(a[0]-b[0])<TOL])
    if len(vertical) not in (2,4) or len({v[0] for v in vertical})!=len(vertical):
        raise ValueError("当前工艺支持有一个左接舌的两壁箱片或四壁箱片。")
    # Hinge grouping uses a rounded key. Clip at the original coincident CAD
    # vertex when it exists, to avoid creating sub-micron strips at the cut.
    ends=[v.Center().x for v in face.Vertices()]
    def clip_axis(x):
        nearest=min(ends,key=lambda c:abs(c-x))
        return nearest if abs(nearest-x)<TOL else x
    xs=[box.xmin,*[clip_axis(v[0]) for v in vertical],box.xmax]
    widths=[b-a for a,b in zip(xs,xs[1:])]
    if widths[0]>=min(widths[1:])-TOL:
        raise ValueError("无法在原生平展左侧确认接舌。")
    horizontal=defaultdict(list)
    for a,b in folds:
        if abs(a[1]-b[1])<TOL:
            col=bisect_right(xs,(a[0]+b[0])/2)-1
            horizontal[col].append((a[1],a[0],b[0]))
    span=len(vertical)
    seam=widths[0]
    clipped=[_clip(face,a,b) for a,b in zip(xs,xs[1:])]
    if sum(len(f.innerWires()) for f in clipped)!=len(face.innerWires()):
        raise ValueError("有内孔跨箱面折位，需实际生产刀线。")
    center_y=sum((a+b)*.5 for _,a,b in vertical)/span
    walls,wall_ranges=[],{}
    for col in range(1,span+1):
        x=(xs[col]+xs[col+1])*.5
        candidates=[j for j,s in enumerate(sections)
                    if s.BoundingBox().xmin<x<s.BoundingBox().xmax and
                    s.BoundingBox().ymin<center_y<s.BoundingBox().ymax]
        if len(candidates)!=1:
            raise ValueError("无法按本张平展确认各箱壁的关联成型面。")
        idx=candidates[0]
        walls.append(idx)
        interval=sections[idx].BoundingBox()
        lo,hi=interval.ymin,interval.ymax
        for y,_,_ in horizontal[col]:
            if y<center_y:
                lo=y
            else:
                hi=y
        wall_ranges[col]=(lo,hi)
    tab_ids=[j for j,s in enumerate(sections) if s.BoundingBox().xmin<xs[1]-TOL and
             s.Center().x<xs[1]]
    if len(tab_ids)!=1:
        raise ValueError("缺少独立的原生钉舌板。")
    ends={len(horizontal[c]) for c in range(1,span+1)}
    if len(ends)!=1 or not ends.issubset({0,1,2}):
        raise ValueError("各壁摇盖端数不一致，请核对箱型。")
    end_count=ends.pop()
    kind=spec.get("production_kind")
    if not kind:
        code=re.search(r"\bfefco[ -]*(\d{4})\b",str(family),re.I)
        kind = {"0200":"half_box","0201":"half_box","0203":"full_box"}.get(code[1]) if code else None
        if not kind and not end_count and (spec.get("part_type")=="sleeve" or re.search(r"围框|圍框|sleeve",str(family),re.I)):
            kind="sleeve"
    if (kind=="sleeve") != (end_count==0) or kind not in ("sleeve","half_box","full_box"):
        raise ValueError("原生折位与生产箱型无法唯一对应。")
    supplied=spec.get("production_input")
    if supplied is not None:
        if not isinstance(supplied,dict) or supplied.get("datum") not in ("inner","outer"):
            raise ValueError("本件需已核量的成型内尺寸或外尺寸。")
        datum,measured=supplied["datum"],supplied.get("dimensions_mm")
    elif span==4:
        other=[p for i,p in enumerate(folded) if i not in [*walls,*tab_ids]]
        measured=_measure_enclosure([folded[i] for i in walls],other)
        datum="inner"
    else:
        raise ValueError("独立两壁箱片需从配套对侧箱壁量取成型尺寸。")
    bottom=min(lo for lo,hi in wall_ranges.values())
    top=max(hi for lo,hi in wall_ranges.values())
    # The model already defines each flap and its setback. Keep those knife
    # edges at their measured distance from the adjacent physical hinge.
    measured_flaps = [d for d in (bottom-box.ymin,box.ymax-top) if d>TOL]
    if len(measured_flaps)!=end_count:
        raise ValueError("摇盖外缘与原生各端折位不一致，需核对本件的同版平展。")
    sizes=calculate_production(spec.get("_production_profile"),kind,spec.get("_production_material"),
                               measured,datum=datum,seam_mm=seam,pieces=2 if span==2 else None,
                               flap_ends=end_count,measured_flaps_mm=measured_flaps,
                               short_side_first=widths[1]<widths[2]-TOL)
    if sizes["status"]!="calculated":
        missing_grade = spec.get("_production_profile") is None or not spec.get("_production_material")
        if missing_grade and kind=="half_box" and span==4:
            adjusted = _round_measured_tail(face,folds,clipped,xs,wall_ranges[span])
            if adjusted:
                face,folds,record = adjusted
                return [(face,folds)],{**sizes,"tail_rounding":record}
        raise ValueError(sizes["reason"])
    if abs(sizes["thickness_mm"]-thickness)>TOL:
        raise ValueError("板材表标称厚度与同版建模板厚不符。")
    dy=sizes["production_mm"][2]-(top-bottom)
    sets=[list(range(1,span+1))]
    if span==4 and len(sizes["pieces"])==2:
        sets=[[1,2],[3,4]]
    finished=[]
    for index,columns in enumerate(sets):
        nominal=sizes["pieces"][index if span==4 else 0]
        spans=nominal["panel_spans_mm"]
        new_x=0.
        surfaces=[]
        scores=[]
        for j,(col,width) in enumerate(zip([0,*columns],[sizes["seam_mm"],*spans],strict=True)):
            a,b=xs[col:col+2]
            xrefs=[(a,new_x),(b,new_x+width)]
            if col:
                lo,hi=wall_ranges[col]
            else:
                lo,hi=bottom,top
            ym=[(lo,lo),(hi,hi+dy)]
            axis_folds=[((x0,y),(x1,y)) for y,x0,x1 in horizontal[col]]
            for x,low,high in vertical:
                if abs(x-a)<TOL or abs(x-b)<TOL:
                    axis_folds.append(((x,low),(x,high)))
            xmap=_axis_map(clipped[col],"x",xrefs,axis_folds)
            ymap=_axis_map(clipped[col],"y",ym,axis_folds)
            surfaces.append(_moved_section(clipped[col],xmap,ymap,(a,b),(lo,hi)))
            if j:
                # At a new cut between halves the copied tab is attached by
                # its own physical source score. The other hinges retain their ends.
                v=vertical[0] if j==1 else vertical[col-1]
                scores.append(((new_x,ymap(v[1])),(new_x,ymap(v[2]))))
                for y,x0,x1 in horizontal[col]:
                    yy=ymap(y)
                    scores.append(((xmap(x0),yy),(xmap(x1),yy)))
            new_x+=width
        united=surfaces[0].fuse(*surfaces[1:]).clean().Faces()
        if len(united)!=1 or not united[0].isValid() or len(united[0].innerWires())!=sum(len(s.innerWires()) for s in surfaces):
            raise ValueError("补偿后的分片连接或内孔不成立，请核对接头。")
        surface = united[0]
        actual = surface.BoundingBox()
        limits = spec["_production_profile"]["sheet_limit_mm"]
        if (abs(actual.xlen - nominal["blank_size_mm"][0]) > TOL
                or actual.xlen > limits[0] + TOL or actual.ylen > limits[1] + TOL):
            raise ValueError("分片实际下料长宽不符或超过板幅。")
        for start, end in scores:
            edge = cq.Edge.makeLine(cq.Vector(*start, actual.zmin), cq.Vector(*end, actual.zmin))
            on_stock = sum(segment.Length() for segment in surface.intersect(edge).Edges())
            if abs(edge.Length()-on_stock) > TOL:
                raise ValueError("补偿后的压线穿出板材或经过开孔。")
        finished.append((surface,scores))
    if sum(len(p.innerWires()) for p,_ in finished)!=len(face.innerWires()):
        raise ValueError("生产分片后的孔数与原纸板不符。")
    return finished,sizes
