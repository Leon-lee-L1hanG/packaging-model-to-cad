"""Derive dimensions only from native circular holes, straight crease lines and three-sided edge slots."""
import math
from ezdxf.math import Vec2
from drafting_linework import curve_ends, param

TOL=1e-5


def snap_points(e):
    kind=e.dxftype()
    if kind=="LINE":
        return [Vec2(e.dxf.start),Vec2(e.dxf.end)]
    if kind in ("CIRCLE","ARC"):
        center=Vec2(e.ocs().to_wcs(e.dxf.center))
        if kind=="CIRCLE":
            r=e.dxf.radius
            return [center,center+(r,0),center-(r,0),center+(0,r),center-(0,r)]
        points=[Vec2(e.start_point),Vec2(e.end_point)]
        # In a planar DXF the native arc's quadrant extrema may lie between its endpoints.
        for angle in (0.,90.,180.,270.):
            if (angle-e.dxf.start_angle)%360 <= (e.dxf.end_angle-e.dxf.start_angle)%360+1e-8:
                points.append(Vec2(next(iter(e.vertices([angle])))))
        return points
    if kind in ("ELLIPSE","SPLINE"):
        return curve_ends(e)
    return []


def check_point(p, geometry):
    if not isinstance(p,(list,tuple)) or len(p)!=2 or not all(math.isfinite(float(v)) for v in p):
        raise ValueError("尺寸取点须为有限的二维毫米坐标。")
    pt=Vec2(p)
    for e in geometry:
        if any(pt.distance(q)<TOL for q in snap_points(e)):
            return
        if e.dxftype()=="LINE" and param(Vec2(e.dxf.start),Vec2(e.dxf.end),pt) is not None:
            return
        if e.dxftype()=="CIRCLE" and abs(Vec2(e.ocs().to_wcs(e.dxf.center)).distance(pt)-e.dxf.radius)<TOL:
            return
    raise ValueError(f"手工标注取点 {p} 未对应到本件已核实的几何端点、直线、圆心或圆周。")


def axis_key(spec):
    kind=spec["type"]
    if kind in ("diameter","radius"):
        return (kind,spec["curve"].dxf.handle)
    if kind=="aligned":
        a,b=spec["p1"],spec["p2"]
        if abs(a[1]-b[1])<TOL:
            kind="x"
        elif abs(a[0]-b[0])<TOL:
            kind="y"
        else:
            return (kind,*sorted(tuple(round(x,5) for x in spec[p]) for p in ("p1","p2")))
    axis=0 if kind=="x" else 1
    # Opposing slots can project onto the same measured interval. The
    # dimension nearest the displayed side serves both when they align.
    return (kind,spec.get("placement","outside"),str(spec.get("view_bounds", "")),
            str(spec.get("opening_id","")),
            *sorted(round(p[axis],5) for p in (spec["p1"],spec["p2"])))


def arc_angle(arc, world_angle=None):
    """Return a WCS direction on this actual arc, or None if the ray misses it."""
    center=Vec2(arc.ocs().to_wcs(arc.dxf.center))
    span=(arc.dxf.end_angle-arc.dxf.start_angle)%360
    if world_angle is None:
        sample=Vec2(next(iter(arc.vertices([arc.dxf.start_angle+span*.36]))))
        return (sample-center).angle_deg
    angle=float(world_angle)
    if not math.isfinite(angle):
        raise ValueError("圆弧标注方向应为有限角度。")
    reached=center+Vec2.from_deg_angle(angle,arc.dxf.radius)
    local=arc.ocs().from_wcs((reached.x,reached.y,arc.start_point.z))
    native=(Vec2(local)-Vec2(arc.dxf.center)).angle_deg
    shift=(native-arc.dxf.start_angle)%360
    return angle if min(shift,360-shift)<1.e-7 or shift<=span+1.e-7 else None


def aligned_endpoint(p,geometry):
    check_point(p,geometry)
    for e in geometry:
        ends=[Vec2(e.dxf.start),Vec2(e.dxf.end)] if e.dxftype()=="LINE" else curve_ends(e)
        if any(Vec2(p).distance(end)<TOL for end in ends):
            return
    raise ValueError(f"斜向尺寸取点 {p} 未对应到实际图元的端点。")


def derived(geometry, cut_layer, fold_layer, ext, openings, *, carton_dimensions=()):
    cut=[e for e in geometry if e.dxf.layer==cut_layer]
    fold=[e for e in geometry if e.dxf.layer==fold_layer and e.dxftype()=="LINE"]
    creases=[(Vec2(e.dxf.start),Vec2(e.dxf.end)) for e in fold]
    wall_x = {round(s[p][0],5) for s in carton_dimensions if s["type"]=="x" for p in ("p1","p2")}
    flap_depths = {round(abs(s["p1"][1]-s["p2"][1]),5) for s in carton_dimensions if s.get("feature")=="flap"}
    score_ends = {(round(a.x,5),round(p.y,5)) for a,b in creases if abs(a.x-b.x)<TOL and round(a.x,5) in wall_x
                  for p in (a,b)}
    anchors=[p for e in cut for p in snap_points(e)]
    circles=[e for e in cut if e.dxftype()=="CIRCLE"]
    bore_circles={e for opening in openings for e in opening["edges"] if e.dxftype()=="CIRCLE"}
    seg=[(Vec2(e.dxf.start),Vec2(e.dxf.end)) for e in cut if e.dxftype()=="LINE"]
    result=[]
    def add(axis,a,b,side,feature):
        if abs(a[axis]-b[axis])>TOL:
            result.append({"type":"xy"[axis],"p1":list(a),"p2":list(b),"side":side,"feature":feature})
    seen_radii=set()
    for circle in circles:
        radius=circle.dxf.radius
        feature="hole_diameter" if circle in bore_circles else "outline_diameter"
        key=(feature,round(radius,5))
        if key not in seen_radii:
            center=Vec2(circle.ocs().to_wcs(circle.dxf.center))
            result.append({"type":"diameter","center":list(center),"radius":radius,"angle":32,"feature":feature})
            seen_radii.add(key)
    for axis,side in [(0,"bottom"),(1,"right")]:
        if not anchors:
            continue
        near_side=lambda p: p[1] if axis==0 else -p[0]
        zeros=sorted(anchors,key=lambda p:(round(p[axis],5),near_side(p)))
        base=zeros[0]
        centers=sorted([Vec2(c.ocs().to_wcs(c.dxf.center)) for c in circles if c in bore_circles],key=lambda c:c[axis])
        previous=base
        for c in centers:
            if c[axis]-previous[axis]>TOL:
                add(axis,previous,c,side,"hole_center")
                previous=c
        crease_positions={}
        for a,b in creases:
            if abs(a[axis]-b[axis])<TOL:
                pos=round(a[axis],5)
                point=min([a,b],key=near_side)
                if pos not in crease_positions or near_side(point)<near_side(crease_positions[pos]):
                    crease_positions[pos]=point
        previous=zeros[0]
        for _,p in sorted(crease_positions.items()):
            add(axis,previous,p,side,"fold_position")
            previous=p
    # In the local (u,v) basis the slot floor is horizontal. Both walls must
    # connect to the outer edge directly or through matching entry bevels.
    diagonals=[(a,b) for a,b in seg if abs(a.x-b.x)>TOL and abs(a.y-b.y)>TOL]
    for width_axis in (0,1):
        deep_axis=1-width_axis
        along=[(a,b) for a,b in seg if abs(a[deep_axis]-b[deep_axis])<TOL]
        walls=[(a,b) for a,b in seg if abs(a[width_axis]-b[width_axis])<TOL]
        # The cut floor can be split at a fold T-junction. Reconstruct only its
        # analysis interval; the delivered CAD entities remain node-to-node.
        rows={}
        for a,b in along:
            rows.setdefault(round(a[deep_axis],5),[]).append(sorted([a,b],key=lambda p:p[width_axis]))
        along=[]
        for intervals in rows.values():
            intervals.sort(key=lambda pair:pair[0][width_axis])
            for lo,hi in intervals:
                if along and abs(along[-1][1][deep_axis]-lo[deep_axis])<TOL and abs(along[-1][1][width_axis]-lo[width_axis])<TOL:
                    along[-1]=(along[-1][0],hi)
                else:
                    along.append((lo,hi))
        def wall_reaches(x,lo,hi):
            intervals=sorted((min(a[deep_axis],b[deep_axis]),max(a[deep_axis],b[deep_axis]))
                             for a,b in walls if abs(a[width_axis]-x)<TOL)
            reach=lo
            for p,q in intervals:
                if p<=reach+TOL and q>reach:
                    reach=q
            return reach>=hi-TOL
        def slot_entry(corner, edge, outward, edge_intervals):
            """Find a continuous wall and its actual entry on the outside edge."""
            u, floor = corner[width_axis], corner[deep_axis]
            ends = [interval[1 if outward == -1 else 0] for interval in edge_intervals]
            def at_boundary(position):
                return any(abs(end-position)<TOL for end in ends)
            if at_boundary(u) and wall_reaches(u,*sorted((floor,edge))):
                p=list(corner)
                p[deep_axis]=edge
                return p,p
            matches=[]
            for a,b in diagonals:
                lip,shoulder=sorted((a,b),key=lambda point:abs(point[deep_axis]-edge))
                if (abs(lip[deep_axis]-edge)>=TOL or abs(shoulder[width_axis]-u)>=TOL
                        or outward*(lip[width_axis]-u)<=TOL or not at_boundary(lip[width_axis])):
                    continue
                v=shoulder[deep_axis]
                if min(floor,edge)+TOL<v<max(floor,edge)-TOL and wall_reaches(u,*sorted((v,floor))):
                    matches.append((list(lip),list(shoulder)))
            return matches[0] if len(matches)==1 else None
        used_depth=set()
        used_bevels=set()
        openings={}
        centered_floors={}
        for a,b in along:
            low,high=sorted([a,b],key=lambda p:p[width_axis])
            floor=low[deep_axis]
            for edge,side in [(ext.extmin[deep_axis],"bottom" if width_axis==0 else "left"),
                              (ext.extmax[deep_axis],"top" if width_axis==0 else "right")]:
                if abs(edge-floor)<TOL:
                    continue
                edge_intervals=[sorted([p[width_axis],q[width_axis]]) for p,q in along
                                if abs(p[deep_axis]-edge)<TOL]
                x,y=low[width_axis],high[width_axis]
                left=slot_entry(low,edge,-1,edge_intervals)
                right=slot_entry(high,edge,1,edge_intervals)
                if not left or not right:
                    continue
                lip0,p=left
                lip1,q=right
                if any(min(end,lip1[width_axis])-max(start,lip0[width_axis])>TOL for start,end in edge_intervals):
                    continue
                run=x-lip0[width_axis]
                if abs(run-(lip1[width_axis]-y))>TOL or abs(p[deep_axis]-q[deep_axis])>TOL:
                    # Mixed/asymmetric entries require their own dimensioning plan.
                    continue
                if run>TOL:
                    bevel=(side,round(run,5),round(abs(p[deep_axis]-edge),5))
                    if bevel not in used_bevels:
                        add(width_axis,lip0,p,side,"slot_chamfer_run")
                        add(deep_axis,lip0,p,"left" if deep_axis==1 else "bottom","slot_chamfer_rise")
                        used_bevels.add(bevel)
                center = round((x+y)/2,5)
                # A carton wall dimension already locates this slot only when
                # the measured score actually terminates at its floor midpoint.
                at_score = width_axis==0 and (center,round(floor,5)) in score_ends
                openings.setdefault((edge,side),[]).append((p,q,at_score))
                centered_floors.setdefault(center,{}).setdefault(edge,set()).add(round(floor,5))
                depth_key=(side,round(abs(edge-floor),5))
                if depth_key not in used_depth and not (at_score and depth_key[1] in flap_depths):
                    add(deep_axis,low,lip0,"left" if deep_axis==1 else "bottom","slot_depth")
                    used_depth.add(depth_key)
        # A crease that joins the midpoints of two opposed slot floors is
        # already located by their widths and edge chain (e.g. a four-slot lid).
        # An eccentric fold or a different free crease still needs a dimension.
        located={round(ext.extmin[width_axis],5)}
        for center,floors in centered_floors.items():
            if len(floors)!=2:
                continue
            ends=[round(p[deep_axis],5) for a,b in creases for p in (a,b)
                  if abs(a[width_axis]-center)<TOL and abs(b[width_axis]-center)<TOL]
            if ends and min(ends) in floors[min(floors)] and max(ends) in floors[max(floors)]:
                located.add(center)
        result=[s for s in result if not (s["feature"]=="fold_position" and s["type"]=="xy"[width_axis]
                and all(round(s[p][width_axis],5) in located for p in ("p1","p2")))]
        widths = {round(b[width_axis]-a[width_axis],5) for mouths in openings.values() for a,b,_ in mouths}
        uniform_width_shown = False
        for (edge,side), mouths in sorted(openings.items(),key=lambda kv: kv[0][0],reverse=width_axis==1):
            edges=[p for pair in along for p in pair if abs(p[deep_axis]-edge)<TOL]
            first=min(edges,key=lambda p:p[width_axis])
            last=max(edges,key=lambda p:p[width_axis])
            previous=first
            chain="slot-chain-"+side
            def chain_dim(a,b,feature):
                if b[width_axis]-a[width_axis]>TOL:
                    add(width_axis,a,b,side,feature)
                    result[-1]["chain"]=chain
            if all(at_score for _,_,at_score in mouths):
                # The panel chain fixes each centre. Clearance between slot
                # edges is derived from those centres and the physical widths.
                for start,end,_ in mouths:
                    if len(widths)>1 or not uniform_width_shown:
                        chain_dim(start,end,"slot_width")
                        uniform_width_shown = True
                continue
            for i,(start,end,_) in enumerate(sorted(mouths,key=lambda pair:pair[0][width_axis])):
                chain_dim(previous,start,"slot_edge_margin" if i==0 else "slot_clear_gap")
                chain_dim(start,end,"slot_width")
                previous=end
            chain_dim(previous,last,"slot_edge_margin")
        # A half-round edge notch needs two different material edges at its
        # mouth. A round corner or a complete bore does not satisfy these tests.
        for arc in (e for e in cut if e.dxftype()=="ARC"):
            span=(arc.dxf.end_angle-arc.dxf.start_angle)%360
            if abs(span-180.)>1e-5:
                continue
            center=Vec2(arc.ocs().to_wcs(arc.dxf.center))
            ends=sorted([Vec2(arc.start_point),Vec2(arc.end_point)],key=lambda p:p[width_axis])
            for edge,side in [(ext.extmin[deep_axis],"bottom" if width_axis==0 else "left"),
                               (ext.extmax[deep_axis],"top" if width_axis==0 else "right")]:
                if any(abs(p[deep_axis]-edge)>TOL for p in [center,*ends]):
                    continue
                edges=[sorted([p,q],key=lambda k:k[width_axis]) for p,q in along if abs(p[deep_axis]-edge)<TOL]
                if not (any(b.distance(ends[0])<TOL for a,b in edges) and
                        any(a.distance(ends[1])<TOL for a,b in edges)):
                    continue
                result.append({"type":"radius","center":list(center),"radius":arc.dxf.radius,
                               "feature":"notch_radius"})
                start=min([p for pair in edges for p in pair],key=lambda p:p[width_axis])
                add(width_axis,start,center,side,"notch_center")
    # Consecutive crease and slot-depth intervals share a baseline. Dimensions
    # of another physical interval can have the same value and must survive.
    for axis,dtype in enumerate(("x","y")):
        occupied=[]
        for s in result:
            if s["type"]!=dtype or s["feature"] not in ("fold_position","slot_depth"):
                continue
            interval=tuple(sorted(round(s[p][axis],5) for p in ("p1","p2")))
            if any(min(interval[1],b)-max(interval[0],a)>TOL for a,b in occupied if (a,b)!=interval):
                continue
            s["chain"]="crease-and-slot-depth-"+dtype
            occupied.append(interval)
    return result
