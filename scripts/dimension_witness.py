"""Find the visible outline on a dimension's projection line, in drawing millimetres."""
import math

from ezdxf.math import Vec2


TOL = 1.e-5


def _line_hits(a, b, tangent, level):
    start, end = a.dot(tangent) - level, b.dot(tangent) - level
    if abs(start) <= TOL:
        yield a
    if abs(end) <= TOL:
        yield b
    if start * end < 0:
        yield a.lerp(b, start / (start - end))


def _conic_hits(center, u, v, start, span, tangent, level):
    # The minor/major vectors are in WCS, including the sense of a negative OCS normal.
    a, b = u.dot(tangent), v.dot(tangent)
    amplitude = math.hypot(a, b)
    delta = level - center.dot(tangent)
    if amplitude <= 1.e-12 or abs(delta) > amplitude + TOL:
        return
    offset = math.acos(max(-1., min(1., delta / amplitude)))
    phase = math.atan2(b, a)
    for angle in (phase - offset, phase + offset):
        distance = (angle - start) % math.tau
        if distance <= span + 1.e-8 or distance >= math.tau - 1.e-8:
            yield center + u * math.cos(angle) + v * math.sin(angle)


def _spline_hits(entity, tangent, level):
    # In homogeneous coordinates a line/spline intersection is a scalar polynomial
    # root on each knot span, even for a rational B-spline. Keep the original curve.
    from scipy.interpolate import BSpline, PPoly

    curve = entity.construction_tool()
    weights = curve.weights() or [1.] * len(curve.control_points)
    coefficients = [(Vec2(p).dot(tangent) - level) * w for p, w in zip(curve.control_points, weights)]
    knots = curve.knots()
    spline = BSpline(knots, coefficients, curve.degree, extrapolate=False)
    polynomial = PPoly.from_spline(spline)
    lower, upper = knots[curve.degree], knots[-curve.degree-1]
    # Include endpoints and extrema. A repeated (tangent) root may be rounded
    # out by the polynomial solver, and an entire span can lie on the line.
    parameters = [*knots, *polynomial.roots(extrapolate=False),
                  *polynomial.derivative().roots(extrapolate=False)]
    for t in parameters:
        if math.isfinite(t) and lower - 1.e-10 <= t <= upper + 1.e-10:
            p = Vec2(curve.point(min(upper, max(lower, t))))
            if abs(p.dot(tangent) - level) <= TOL:
                yield p


def _hits(entity, tangent, level):
    kind = entity.dxftype()
    if kind == "LINE":
        yield from _line_hits(Vec2(entity.dxf.start), Vec2(entity.dxf.end), tangent, level)
    elif kind in ("ARC", "CIRCLE"):
        center = Vec2(entity.ocs().to_wcs(entity.dxf.center))
        east, north = (Vec2(p) - center for p in entity.vertices([0., 90.]))
        start = math.radians(entity.dxf.get("start_angle", 0.)) if kind == "ARC" else 0.
        span = math.radians((entity.dxf.end_angle - entity.dxf.start_angle) % 360) if kind == "ARC" else math.tau
        yield from _conic_hits(center, east, north, start, span, tangent, level)
    elif kind == "ELLIPSE":
        ellipse = entity.construction_tool()
        yield from _conic_hits(Vec2(ellipse.center), Vec2(ellipse.major_axis), Vec2(ellipse.minor_axis),
                               ellipse.start_param, ellipse.param_span, tangent, level)
    elif kind == "SPLINE":
        yield from _spline_hits(entity, tangent, level)
    elif kind in ("LWPOLYLINE", "POLYLINE"):
        for segment in entity.virtual_entities():
            yield from _hits(segment, tangent, level)


def outer_witness_anchor(geometry, bounds, point, tangent, outward):
    """Return the outermost real hit at the measured station in the selected view."""
    point, tangent, outward = Vec2(point), Vec2(tangent), Vec2(outward)
    level = point.dot(tangent)
    best = None
    for entity in geometry:
        if entity.dxf.layer.rsplit("_", 1)[-1].upper() not in ("CUT", "VIEW", "SECTION"):
            continue
        for hit in _hits(entity, tangent, level):
            if not (bounds.extmin.x-TOL <= hit.x <= bounds.extmax.x+TOL and
                    bounds.extmin.y-TOL <= hit.y <= bounds.extmax.y+TOL):
                continue
            if best is None or hit.dot(outward) > best.dot(outward):
                best = hit
    if best is None:
        raise ValueError(f"未在所选视图找到尺寸取点 {tuple(point)} 的外轮廓投影。")
    # Preserve the measured station to machine precision, including a tangent hit
    # where the transferred STEP/DXF bounds differ by a few micrometres.
    return point + outward * (best - point).dot(outward)
