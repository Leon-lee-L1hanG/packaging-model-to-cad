"""Identify complete FEFCO state branches and prepare geometry-backed carton review rows."""
from collections import Counter, defaultdict
from bisect import bisect_right
from itertools import combinations
from pathlib import Path
import re

import cadquery as cq
from cadquery.occ_impl.exporters.dxf import DxfDocument

from native_carton import FEFCO, SLEEVE, TOL, draw_native_carton
from step_inventory import digest, read_solids


_SEAM = re.compile(r"\b(?:glue|joint|stitch(?:ing)?)\s*[- ]?(?:flap|tab)\b|粘[口舌边]|接舌|钉[条舌]", re.I)
_CLOSED = {"closed", "cerrado", "成型", "闭合"}
_FLAT = {"plano", "flat", "unfolded", "平展"}


def _state_groups(paths, states):
    branches = defaultdict(set)
    for index, alternatives in paths.items():
        for path in alternatives:
            for pos, node in enumerate(path[:-1]):
                if (FEFCO.search(node) or SLEEVE.search(node)) and path[pos+1].casefold() in states:
                    branches[tuple(path[:pos+1])].add(index)
    families = Counter(branch[-1].casefold() for branch in branches)
    membership = Counter(i for members in branches.values() for i in members)
    return {branch[-1]: sorted(members) for branch, members in branches.items()
            if families[branch[-1].casefold()] == 1 and all(membership[i]==1 for i in members)}


def carton_groups(names, paths):
    """Return only uniquely identifiable carton state groups; indices are one-based."""
    # Some exporters flatten two same-named instances to the very same name path.
    # Multiple joining tabs cannot certify that the subtree is one single blank.
    return {family:ids for family,ids in _state_groups(paths,_CLOSED).items()
            if sum(bool(_SEAM.search(names.get(i) or "")) for i in ids) <= 1}


def _forward(direction):
    """Fix the sign of a unit axis using its largest world component."""
    return direction if max(direction.toTuple(), key=abs) > 0 else -direction


def _connections(shapes):
    # Adjacent boards share a cylindrical hinge axis AND a nonzero interval on it.
    axes = defaultdict(list)
    for i, shape in shapes.items():
        for face in shape.Faces():
            if face.geomType() != "CYLINDER":
                continue
            cyl = face._geomAdaptor().Cylinder()
            axis = _forward(cq.Vector(cyl.Axis().Direction()))
            origin = cq.Vector(cyl.Location())
            foot = origin - axis * origin.dot(axis)
            key = tuple(round(v, 5) for v in (*axis.toTuple(), *foot.toTuple(), cyl.Radius()))
            ends = [v.Center().dot(axis) for v in face.Vertices()]
            if ends:
                axes[key].append((i, min(ends), max(ends), axis, foot))
    links = defaultdict(dict)
    for members in axes.values():
        for (i,a,b,axis,foot),(j,c,d,_,_) in combinations(members, 2):
            lo, hi = max(a,c), min(b,d)
            if i == j or hi-lo <= TOL:
                continue
            if j in links[i]:
                raise ValueError("同一对箱片的公共铰轴有歧义。")
            links[i][j] = links[j][i] = (axis, foot + axis*((lo+hi)*.5))
    return links


def _panel_keys(shapes, names):
    labels = {i: str(names.get(i, "")).strip().casefold() for i in shapes}
    if not all(labels.values()):
        raise ValueError("箱片原生零件名不完整。")
    tabs = [i for i, label in labels.items() if _SEAM.search(label)]
    links = _connections(shapes)
    if len(tabs)!=1 or len(links[tabs[0]])!=1:
        raise ValueError("无法唯一确定接舌及其实际铰轴。")
    tab = tabs[0]
    wall, = links[tab]
    up, _ = links[tab][wall]
    counts = Counter(labels.values())
    keys = {}
    for i, label in labels.items():
        key = (label,)
        if counts[label]>1:
            if len(links[i])!=1:
                raise ValueError("同名箱片的铰接位置不唯一。")
            parent, = links[i]
            _, midpoint = links[i][parent]
            offset = (midpoint - shapes[parent].Center()).dot(up)
            if abs(offset)<TOL or counts[labels[parent]]!=1:
                raise ValueError("同名摇盖缺少可核对的箱面及端部位置。")
            key += (labels[parent], 1 if offset>0 else -1)
        if key in keys:
            raise ValueError("同名摇盖位于同一箱面和端部，无法唯一对应。")
        keys[key] = i
    return keys, tab, wall, up


def _dimensions(space, cut_layer="CUT", fold_layer="FOLD"):
    cut_lines = [(e.dxf.start,e.dxf.end) for e in space.query(f'LINE[layer=="{cut_layer}"]')]
    cuts = [p for pair in cut_lines for p in pair]
    folds = [(e.dxf.start,e.dxf.end) for e in space.query(f'LINE[layer=="{fold_layer}"]')]
    uprights = sorted((min((a,b),key=lambda p:p.y) for a,b in folds if abs(a.x-b.x)<TOL),key=lambda p:p.x)
    across = [(a,b) if a.x<b.x else (b,a) for a,b in folds if abs(a.y-b.y)<TOL]
    result = []
    def dim(axis, a, b, row, feature=None):
        if abs(getattr(a,axis)-getattr(b,axis))>TOL:
            result.append(dict(type=axis,p1=[a.x,a.y],p2=[b.x,b.y],row=row))
            if feature:
                result[-1]["feature"]=feature
    if cuts and uprights:
        left = min(cuts,key=lambda p:(p.x,p.y))
        if abs(left.x)<TOL:
            dim("x",left,uprights[0],2)
        right = max(cuts,key=lambda p:(p.x,-p.y))
        for a,b in zip(uprights,[*uprights[1:],right]):
            dim("x",a,b,1)
    # Each wall can have different crease positions, even when opposite walls
    # have the same length. Group its two flap hinges between the wall creases.
    divisions = [p.x for p in uprights]
    walls = defaultdict(list)
    for a,b in across:
        walls[bisect_right(divisions,(a.x+b.x)/2)].append((a,b))
    seen = set()
    def vertical(role, a, b, row):
        length = round(abs(a.y-b.y), 4)
        if (role,length) not in seen:
            dim("y",a,b,row,feature=role)
            seen.add((role,length))
    for column in sorted(walls,reverse=True):
        hinges = sorted(walls[column],key=lambda pair:pair[1].y)
        if len(hinges)==1 and column>0 and cuts:
            _, crease = hinges[0]
            x0 = divisions[column-1]
            x1 = divisions[column] if column<len(divisions) else max(p.x for p in cuts)
            # The vertical hinges are on the body side of the lone flap crease.
            # A single open rim can run unbroken across several panels.
            levels = [p.y-crease.y for a,b in folds if abs(a.x-b.x)<TOL and
                      (abs(a.x-x0)<TOL or abs(a.x-x1)<TOL) for p in (a,b)]
            if not levels or min(levels)<-TOL and max(levels)>TOL:
                continue
            body_side = 1 if max(levels)>TOL else -1
            # Intersect horizontal cut edges with this panel, so a neighbouring
            # flap length or a continuous rim's remote endpoint cannot be used.
            points = [p for p in cuts if x0+TOL<p.x<x1-TOL]
            for a,b in cut_lines:
                left,right = max(x0,min(a.x,b.x)),min(x1,max(a.x,b.x))
                if abs(a.y-b.y)<TOL and right-left>TOL:
                    points.append(a.lerp(b,(right-a.x)/(b.x-a.x)))
            for role,sign,row in (("flap",-body_side,1),("wall",body_side,2)):
                tips = [p for p in points if sign*(p.y-crease.y)>TOL]
                if tips:
                    vertical(role, max(tips,key=lambda p:(round(sign*p.y,5),p.x)), crease, row)
            continue
        if len(hinges)!=2:
            continue
        low, high = hinges
        for sign,(a,b) in ((-1,low),(1,high)):
            # A hinge may stop short of both flap corners. Use the full wall
            # interval, excluding the knife line shared with an adjacent wall.
            x0 = divisions[column-1] if column else float("-inf")
            x1 = divisions[column] if column<len(divisions) else float("inf")
            tips = [p for p in cuts if x0+TOL<p.x<x1-TOL and sign*(p.y-b.y)>TOL]
            if tips:
                tip = max(tips,key=lambda p:(round(sign*p.y,5),p.x))
                vertical("flap",tip,b,1)
        vertical("wall",low[1],high[1],2)
    return result


def carton_row(family, indices, names, formed_shapes, flat_path=None):
    """Return one complete carton, falling back to formed views on unverified flat evidence."""
    def as_solid(shape):
        return shape if isinstance(shape,cq.Shape) else cq.Solid(shape)
    shaped = {i: as_solid(formed_shapes[i] if isinstance(formed_shapes,dict) else formed_shapes[i-1]) for i in indices}
    code = FEFCO.search(family)
    row = dict(id=f"BOX-{indices[0]}", role="packaging", name=f"外箱（FEFCO {code.group(1)}）" if code else family,
               part_category="carton", part_type="box" if code else "sleeve", method="views", solid_indices=list(indices),
               quantity=1, selection_basis=f"原生装配 {family} 的完整成型子树。")
    flute = re.search(r"\b([abcef]{1,3})[ -]+flute\b",family,re.I)
    if flute:
        row.update(material=flute.group(1).upper()+"楞瓦楞纸板",corrugated=True)
        bounds = cq.Compound.makeCompound(list(shaped.values())).BoundingBox()
        row["flute"] = {"view":"front","center_mm":[bounds.xlen/2,bounds.zlen/2]}
    if not flat_path:
        row["notes"] = "成型审图，需同一箱体的原生平展状态核对展开。"
        return row
    try:
        flat_path = Path(flat_path).resolve()
        flat_names, paths = {}, {}
        solids = read_solids(flat_path, [], flat_names, paths)
        matches = [ids for name,ids in _state_groups(paths,_FLAT).items() if name.casefold()==family.casefold()]
        if len(matches)!=1 or len(matches[0])!=len(indices):
            raise ValueError("同版平展箱体或完整板件数量无法对应。")
        flat = {i:as_solid(solids[i-1]) for i in matches[0]}
        formed_keys,_,_,old_up = _panel_keys(shaped,names)
        flat_keys,tab,wall,up = _panel_keys(flat,flat_names)
        if formed_keys.keys()!=flat_keys.keys():
            raise ValueError("当前箱片在成型与平展中的原名、所属箱面或所处端部不匹配。")
        if any(len(key)>1 for key in formed_keys):
            # The physical end identified by a signed axis must survive the native state change.
            from model_geometry import discrepancy
            if old_up.dot(up)<1-1e-6 or not any(len(key)==1 and abs(shaped[i].Volume()-flat[flat_keys[key]].Volume())<TOL
                    and shaped[i].Center().sub(flat[flat_keys[key]].Center()).Length<TOL
                    and discrepancy(shaped[i],flat[flat_keys[key]])<TOL for key,i in formed_keys.items()):
                raise ValueError("重名摇盖的成型和平展坐标间缺少固定箱片，无法区分上下端。")
        paired = {index:flat_keys[key] for key,index in formed_keys.items()}
        face = max((f for f in flat[wall].Faces() if f.geomType()=="PLANE"),key=lambda f:f.Area())
        across = up.cross(face.normalAt())
        if across.Length < TOL:
            raise ValueError("接舌铰轴与平展板的板面不一致。")
        across = across.normalized()
        if across.dot(flat[wall].Center()-flat[tab].Center()) < 0:
            across = -across
        normal = across.cross(up).normalized()
        native = {**row,"method":"native_carton","process":dict(
            basis=f"{family} 成型及平展状态按箱片原名和真实公共铰轴配对。",
            flat_step=str(flat_path),flat_step_sha256=digest(flat_path),flat_indices=[paired[i] for i in indices],
            flat_normal=list(normal.toTuple()),flat_x_axis=list(across.toTuple()))}
        native.pop("flute",None)
        drawing = DxfDocument()
        layers = {role:role for role in ("CUT","FOLD")}
        for role in layers:
            drawing.add_layer(role,color=7 if role=="CUT" else 1)
        info = draw_native_carton(drawing,native,list(shaped.values()),layers,flat_path.parent,family.casefold())
        native["auto_feature_dimensions"] = info["holes"] > 0
        native["dimensions"] = _dimensions(drawing.msp)
        return native
    except (ValueError, OSError) as exc:
        row["notes"] = f"成型审图。展开待核：{exc}"
        return row
