"""Find closed internal cutouts and attach local dimensions to their actual geometry."""
from ezdxf import bbox, edgeminer, edgesmith
from ezdxf.math import Vec2, area, is_point_in_polygon_2d
from ezdxf.path import make_path

from drafting_features import snap_points


TOL = 1e-5


def internal_openings(cuts):
    paths = []
    for e in cuts:
        if e.dxftype() in ("CIRCLE", "ELLIPSE", "SPLINE"):
            p = make_path(e)
            if p.is_closed:
                paths.append(([e], p))
    edges = list(edgesmith.edges_from_entities_2d(cuts, gap_tol=TOL))
    if edges:
        for chain in edgeminer.find_all_simple_chains(edgeminer.Deposit(edges, gap_tol=TOL)):
            if edgeminer.is_loop(chain, gap_tol=TOL):
                paths.append(([e.payload for e in chain], edgesmith.path2d_from_chain(chain)))
    rings = []
    for entities, path in paths:
        vertices = [Vec2(p) for p in path.flattening(.01)]
        if len(vertices) >= 4 and abs(area(vertices)) > TOL:
            rings.append({"edges": entities, "polygon": vertices, "area": abs(area(vertices)),
                          "bounds": bbox.extents(entities)})
    openings = []
    for ring in rings:
        containers = sorted((r for r in rings if r["area"] > ring["area"] and
                             is_point_in_polygon_2d(ring["polygon"][0], r["polygon"]) > 0),
                            key=lambda r: r["area"])
        if len(containers) % 2:
            ring["outer"] = containers[0]
            ring["id"] = len(openings) + 1
            openings.append(ring)
    return openings


def opening_dimensions(openings, folds):
    result = []
    for hole in openings:
        if len(hole["edges"]) == 1 and hole["edges"][0].dxftype() == "CIRCLE":
            continue  # The native diameter and circular-hole position dimensions cover this case.
        bounds = hole["bounds"]
        points = [p for e in hole["edges"] for p in snap_points(e)]
        for axis in (0, 1):
            ends = []
            for extremum in [bounds.extmin[axis], bounds.extmax[axis]]:
                actual = [p for p in points if abs(p[axis] - extremum) < TOL]
                if actual:
                    ends.append(min(actual, key=lambda p: p[1-axis]) if axis == 0
                                else max(actual, key=lambda p: p[1-axis]))
            if len(ends) != 2:
                continue  # Bounding-box extrema alone are insufficient manufacturing witnesses.
            common = {"type": "xy"[axis], "opening_id": hole["id"], "placement": "inside"}
            result.append({**common, "p1": list(ends[0]), "p2": list(ends[1]),
                           "feature": ("opening_width", "opening_height")[axis]})
            # Locate against the nearest intersected orthogonal crease or outside edge.
            # Only use original LINEs: tessellated silhouettes must not create references.
            candidates = []
            for end, sign in zip(ends, [-1., 1.]):
                for line in list(hole["outer"]["edges"]) + folds:
                    if line.dxftype() != "LINE":
                        continue
                    a, b = Vec2(line.dxf.start), Vec2(line.dxf.end)
                    if abs(a[axis] - b[axis]) > TOL or not (
                            min(a[1-axis], b[1-axis])-TOL <= end[1-axis] <= max(a[1-axis], b[1-axis])+TOL):
                        continue
                    distance = sign*(a[axis] - end[axis])
                    if distance > TOL:
                        ref = list(end)
                        ref[axis] = a[axis]
                        candidates.append((distance, -sign, list(end), ref))
            if candidates:
                _, _, p, ref = min(candidates, key=lambda item: (round(item[0], 5), item[1]))
                result.append({**common, "p1": p, "p2": ref,
                               "feature": ("opening_x_clearance", "opening_y_clearance")[axis]})
    return result
