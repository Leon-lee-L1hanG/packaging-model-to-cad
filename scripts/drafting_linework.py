"""Prepare independently selectable cutting and creasing straight segments in millimetres."""
import math
from collections import Counter
from ezdxf.math import Vec2

TOL = 1e-6


def point_key(p):
    return tuple(round(v / TOL) for v in Vec2(p))


def param(a, b, p):
    v = b - a
    n = v.dot(v)
    if n <= TOL*TOL:
        return None
    t = (p - a).dot(v) / n
    if (a + t*v).distance(p) <= TOL and -TOL <= t * math.sqrt(n) <= math.sqrt(n) + TOL:
        return min(1.0, max(0.0, t))
    return None


def line_nodes(a, b, c, d):
    v, w = b-a, d-c
    cross = v.det(w)
    if abs(cross) <= 1e-14 * max(1, v.magnitude*w.magnitude):
        return [p for p in (a, b, c, d) if param(a,b,p) is not None and param(c,d,p) is not None]
    hit = a + v*((c-a).det(w)/cross)
    return [hit] if param(a,b,hit) is not None and param(c,d,hit) is not None else []


def round_nodes(a, b, curve):
    center = Vec2(curve.ocs().to_wcs(curve.dxf.center))
    v = b-a
    foot = a + v*((center-a).dot(v)/v.dot(v))
    delta = curve.dxf.radius**2 - foot.distance(center)**2
    if delta < -TOL*max(1.0, curve.dxf.radius):
        return []
    d = v.normalize(math.sqrt(max(0, delta))) if delta > 0 else Vec2()
    points = [p for p in (foot+d,foot-d) if param(a,b,p) is not None]
    if curve.dxftype() != "ARC":
        return points
    result = []
    for p in points:
        ocs_p = curve.ocs().from_wcs((p.x, p.y, curve.start_point.z))
        angle = math.degrees(math.atan2(ocs_p.y-curve.dxf.center.y, ocs_p.x-curve.dxf.center.x))
        if (angle-curve.dxf.start_angle) % 360 <= (curve.dxf.end_angle-curve.dxf.start_angle) % 360 + 1e-7:
            result.append(p)
    return result


def curve_ends(curve):
    kind = curve.dxftype()
    if kind in ("ARC", "ELLIPSE"):
        a, b = Vec2(curve.start_point), Vec2(curve.end_point)
        return [] if a.isclose(b, abs_tol=TOL, rel_tol=0) else [a,b]
    if kind == "SPLINE":
        tool = curve.construction_tool()
        knots = tool.knots()
        a, b = Vec2(tool.point(knots[tool.degree])), Vec2(tool.point(knots[-tool.degree-1]))
        return [] if a.isclose(b, abs_tol=TOL, rel_tol=0) else [a,b]
    return []


def prepare_paths(groups):
    """Return split straight edges, original analytic curves and a degree check for CUT."""
    strokes, curves = [], []
    dropped = 0
    for role in ("CUT","FOLD"):
        for item in groups.get(role, []):
            entities = item.virtual_entities() if item.dxftype() in ("POLYLINE","LWPOLYLINE") else [item]
            for e in entities:
                if e.dxftype() != "LINE":
                    if e.dxftype() not in ("CIRCLE","ARC","ELLIPSE","SPLINE"):
                        raise ValueError(f"不支持的工艺曲线 {e.dxftype()}")
                    curves.append((role,e))
                    continue
                a, b = Vec2(e.dxf.start), Vec2(e.dxf.end)
                if a.distance(b) <= TOL:
                    dropped += 1
                else:
                    strokes.append((role, a, b, [0.,1.]))
    for i, (_, a, b, nodes) in enumerate(strokes):
        for _, c, d, other in strokes[i+1:]:
            for p in line_nodes(a,b,c,d):
                nodes.append(param(a,b,p))
                other.append(param(c,d,p))
        for _, curve in curves:
            hits = curve_ends(curve)
            if curve.dxftype() in ("ARC","CIRCLE"):
                hits.extend(round_nodes(a,b,curve))
            for p in hits:
                t = param(a,b,p)
                if t is not None:
                    nodes.append(t)
    unique = {}
    for role, a, b, nodes in strokes:  # CUT precedes FOLD where they cover the same segment.
        v = b-a
        last = 0.
        for t in sorted(set(nodes)):
            if (t-last)*v.magnitude <= TOL:
                continue
            p, q = a+last*v, a+t*v
            key = tuple(sorted((point_key(p),point_key(q))))
            if key in unique:
                dropped += 1
            else:
                unique[key] = (role,p,q)
            last = t
    degree = Counter()
    for role,p,q in unique.values():
        if role == "CUT":
            degree.update([point_key(p),point_key(q)])
    for role,curve in curves:
        if role == "CUT":
            degree.update(point_key(p) for p in curve_ends(curve))
    bad = [([x*TOL,y*TOL], n) for (x,y),n in degree.items() if n != 2]
    return list(unique.values()), curves, {
        "overlapping_or_zero_length_segments_removed": dropped,
        "cut_nodes_with_degree_other_than_two": bad,
        "all_straight_segments_split": True,
        "degree_check_note": "节点度数是轮廓检查之一，不能独自证明加工可行。",
    }
