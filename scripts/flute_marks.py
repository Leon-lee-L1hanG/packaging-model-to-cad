"""Place editable corrugation-direction symbols on material, in local drawing coordinates."""
import math
import re
from collections import Counter

import numpy as np
from ezdxf import bbox
from ezdxf.enums import TextEntityAlignment
from ezdxf.path import make_path


def _part_type(part, spec):
    """Classify the drawn packaging part, not the enclosing assembly or its contents."""
    types = {"sleeve", "box", "divider", "cap", "flat_pad"}
    declared = spec.get("part_type")
    method = part.get("method") or part.get("kind")
    if declared is not None:
        if not isinstance(declared, str) or declared not in types:
            raise ValueError(f"{part['id']}: part_type 应为 sleeve、box、divider、cap 或 flat_pad。")
        if method in ("sleeve", "cap") and (declared in ("cap", "flat_pad")) != (method == "cap"):
            raise ValueError(f"{part['id']}: part_type 与展开模板的默认楞向冲突，请核对该件类型。")
        return declared
    if method in ("sleeve", "cap"):
        return method
    name = str(spec.get("name") or part.get("name") or "").strip().casefold()
    # CAD part lists commonly distinguish 平卡1/平卡2 or 刀卡 A/B.
    name = re.sub(r"(?<=[\u4e00-\u9fff])\s*[-_]?\s*(?:[a-z]\d*|\d+号?|[（(]\s*[a-z0-9]+\s*[）)])$", "", name)
    # Match the part noun at the end. A 纸箱内衬 is not itself a 箱.
    if re.search(r"(?:天地盖(?:纸?[箱盒]型?)?|[天地上下顶底]盖|开槽盖)片?$|\b(?:top|bottom) (?:cap|lid)$", name):
        return "cap"
    if re.search(r"平卡(?:片)?$|\bflat (?:pad|card)$", name):
        return "flat_pad"
    if re.search(r"围框(?:片)?$|\bsleeve$", name):
        return "sleeve"
    if re.search(r"刀卡(?:片)?$|\bdivider$", name):
        return "divider"
    if re.search(r"[箱盒]型?$|\b(?:box|carton)$", name):
        return "box"
    return None


def _flute_spec(part, spec):
    key = part["id"]
    material = str(spec.get("material") or part.get("material") or "").strip().lower()
    declared = spec.get("corrugated")
    if declared is not None and type(declared) is not bool:
        raise ValueError(f"{key}: corrugated 须为 true 或 false。")
    # Stock codes use the number of flutes, profile and board basis weight.
    negative = re.search(r"非瓦楞|无瓦楞|non[\s-]*corrugated|uncorrugated|瓦楞塑料|corrugated\s+plastic", material)
    stock = re.search(r"瓦楞|瓦愣|坑纸|坑板|[abcef]{1,3}\s*[瓦楞坑]|[一二三单双五七]层瓦|corrugat|\b[abcef][ -]*flute\b|(?<![a-z0-9])[123][abcef]{1,3}\s*\d{3,4}(?!\d)|[kab]\s*=\s*[kab]", material)
    known_board = bool(stock and not negative)
    flute = spec.get("flute")
    if declared is False and (known_board or flute is not None):
        raise ValueError(f"{key}: 材质或 flute 与 corrugated=false 冲突，请核实板材。")
    obvious_other = re.search(r"泡棉|泡沫|珍珠棉|海绵|蜂窝|灰板|白卡纸|木|胶合板|金属|塑料|中空板|\b(epe|eva|epp|eps|foam|honeycomb|plywood|wood|steel|plastic)\b", material)
    if (flute is not None or declared is True) and (negative or (obvious_other and not known_board)):
        raise ValueError(f"{key}: 楞向与填写的非瓦楞板材质冲突，请核对当前件或面层。")
    placement_only = isinstance(flute, dict) and not (flute.keys() - {"center_mm", "view"})
    use_default = flute is None or placement_only
    if use_default and declared is not True and not known_board and (obvious_other or negative):
        return None
    kind = _part_type(part, spec) if use_default and declared is not False else None
    if flute is None and spec.get("model_review") is True:
        if (not material and declared is None) or not kind or spec.get("formed_review_only"):
            # The model alone may not document the board, its type or a host face.
            return None
    if declared is None and not known_board and use_default:
        # Formed review views carry no cutting path. Their shape alone does not establish stock.
        if flute is None and (part.get("method") or part.get("kind")) in ("views", "section"):
            return None
        paper_words = re.search(r"纸箱|纸板|纸盒|cardboard|paperboard|carton", material + str(part.get("name","")).lower())
        if not (obvious_other or negative) and (paper_words or kind):
            raise ValueError(f"{key}: 当前材质未明确是否为瓦楞纸板，请按实物或BOM填写 corrugated。")
        return None
    if declared is False:
        return None
    if use_default and kind:
        if obvious_other and declared is not True:
            raise ValueError(f"{key}: 混合材料请先确认当前标记所在的瓦楞板面。")
        name = {"sleeve":"围框", "box":"箱型", "divider":"刀卡", "cap":"天地盖", "flat_pad":"平卡"}[kind]
        flute = dict(flute or {})
        if kind in ("cap", "flat_pad"):
            flute.update(symbol="omni", basis=f"{name}件型默认万向。")
        else:
            flute.update(symbol="triangle", angle_deg=90, basis=f"{name}件型默认瓦楞沿本件图面向上。")
    if not isinstance(flute, dict) or flute.get("symbol") not in ("triangle", "circle", "omni"):
        raise ValueError(f"{key}: 请明确瓦楞件的 part_type 或填写完整的 flute（symbol、方向及工艺依据）。")
    if not isinstance(flute.get("basis"), str) or not flute["basis"].strip():
        raise ValueError(f"{key}: 缺少 flute.basis，请记录已确认楞向或允许全向的来源。")
    if flute["symbol"] == "omni":
        if "angle_deg" in flute:
            raise ValueError(f"{key}: omni 为已确认的全向，不能同时有指定角度。")
    else:
        value = flute.get("angle_deg")
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f"{key}: 请提供基于本件二维坐标的 flute.angle_deg；水平方向为 0°，逆时针为正。")
    return flute


def _outline_segments(entities, sagitta):
    segments = []
    for e in entities:
        kind = e.dxftype()
        if kind == "LINE":
            points = [e.dxf.start, e.dxf.end]
        elif kind in ("ARC", "CIRCLE", "ELLIPSE", "SPLINE", "LWPOLYLINE", "POLYLINE"):
            points = list(make_path(e).flattening(sagitta, segments=8))
        else:
            continue
        for a, b in zip(points, points[1:]):
            if math.hypot(a.x-b.x, a.y-b.y) > 1e-9:
                segments.append(((a.x,a.y),(b.x,b.y)))
    return np.asarray(segments, dtype=float).reshape(-1,2,2)


def _dimension_obstacles(dims, other, sagitta):
    # Arrow inserts and text have an area. A single bounding box around a whole
    # dimension would also suppress the empty space between its witness lines.
    segments = []
    rectangles = []
    for e in [*other, *(g for dim in dims for g in dim.get_geometry_block())]:
        kind = e.dxftype()
        if kind in ("TEXT", "MTEXT", "INSERT", "SOLID"):
            b = bbox.extents([e])
            if b.has_data:
                rectangles.append([b.extmin.x,b.extmin.y,b.extmax.x,b.extmax.y])
        elif kind != "POINT":
            segments.extend(_outline_segments([e], sagitta))
    return (np.asarray(segments, dtype=float).reshape(-1,2,2),
            np.asarray(rectangles, dtype=float).reshape(-1,4))


def _covered_by_contour(x, y, contour):
    a, b = contour[:,0], contour[:,1]
    rows = (a[:,1] > y) != (b[:,1] > y)
    low, high = a[rows], b[rows]
    hits = low[:,0] + (y-low[:,1])*(high[:,0]-low[:,0])/(high[:,1]-low[:,1])
    return bool(np.count_nonzero(hits > x) % 2)


def _free_circle(contour, obstacles, rectangles, height, preferred):
    a, b = obstacles[:,0], obstacles[:,1]
    vector = b-a
    lengths2 = np.einsum("ij,ij->i", vector, vector)
    lo, hi = contour.min(axis=(0,1)), contour.max(axis=(0,1))
    size = hi-lo
    padding = max(.08, height*.18)
    nominal = min(2.5*height, .22*min(size))
    minimum = min(nominal, height*1.05)
    if nominal < height*.6:
        raise ValueError("选定视图/零件过窄，放不下可辨识的瓦楞方向标记。")
    middle = (lo+hi)*.5
    best = None
    def consider(pos):
        nonlocal best
        if not _covered_by_contour(*pos, contour):
            return False
        relative = pos-a
        along = np.clip(np.einsum("ij,ij->i",relative,vector)/lengths2,0.,1.)
        delta = relative-along[:,None]*vector
        distance = math.sqrt(np.min(np.einsum("ij,ij->i",delta,delta)))
        if len(rectangles):
            nearest = np.maximum(np.maximum(rectangles[:,:2]-pos, pos-rectangles[:,2:]), 0.)
            distance = min(distance, math.sqrt(np.min(np.einsum("ij,ij->i", nearest,nearest))))
        radius = min(nominal, distance-padding)
        if radius < minimum:
            return False
        if best is None or radius > best[1]:
            best = pos, radius
        return radius >= nominal
    if preferred is not None:
        consider(preferred)
    else:
        # Search the sheet in display-size units, preferring the middle of a
        # clear panel. Caps and slotted inserts can have a hole at the box centre.
        for count in (11, 29):
            grid = [lo + size*np.array((u,v)) for u in np.arange(1,count)/count
                    for v in np.arange(1,count)/count]
            grid.append(middle)
            grid.sort(key=lambda p: np.linalg.norm((p-middle)/size))
            if any(consider(p) for p in grid):
                break
    if best is None:
        raise ValueError("零件内没有足够的无障碍楞向标记位置，请选材料实面、调整局部尺寸或改用适当的视图。")
    return best


def _view_contour(part, flute, names, geometry):
    method = part.get("method") or part.get("kind")
    center = flute.get("center_mm")
    if center is not None:
        if not isinstance(center,(list,tuple)) or len(center)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in center):
            raise ValueError("flute.center_mm 需要两个有限毫米数值。")
        center = np.asarray(center, dtype=float)
    if method not in ("views", "projection", "section"):
        if "view" in flute:
            raise ValueError("展开图的楞向已采用本件二维坐标，无需指定 flute.view。")
        return [e for e in geometry if e.dxf.layer == names.get("CUT")], center
    name = flute.get("view")
    views = [v for v in part.get("views",[]) if v.get("view") == name]
    if len(views) != 1 or center is None:
        raise ValueError("成型图需明确 flute.view 与该视图内已核实在材料面上的 flute.center_mm（相对该视图左下角）。")
    view = views[0]
    origin, size = np.asarray(view["origin_mm"]), np.asarray(view["size_mm"])
    if not np.all((center>0)&(center<size)):
        raise ValueError("flute.center_mm 位于选定视图之外。")
    wanted = names.get("SECTION" if name=="section" else "VIEW")
    contour = []
    for e in geometry:
        if e.dxf.layer == wanted:
            bounds = bbox.extents([e])
            if bounds.has_data and all(origin[i]-.025 <= bounds.extmin[i] <= bounds.extmax[i] <= origin[i]+size[i]+.025 for i in range(2)):
                contour.append(e)
    return contour, center+origin


def _draw(space, layer, symbol, deg, center, radius):
    attrs = {"layer":layer,"color":256}
    entities = []
    theta = math.radians(deg or 0.)
    axis = np.array((math.cos(theta), math.sin(theta)))
    cross = np.array((-axis[1], axis[0]))
    def point(u,v):
        return tuple(center+radius*(u*axis+v*cross))
    def line(a,b):
        entities.append(space.add_line(point(*a),point(*b),dxfattribs=attrs))
    if symbol == "triangle":
        vertices = [(1.,0.),(-.6,.72),(-.6,-.72)]
        for a,b in zip(vertices, vertices[1:]+vertices[:1]):
            line(a,b)
        for offset in (-.36,0.,.36):
            line((-.6,offset), (1.-1.6*abs(offset)/.72,offset))
    else:
        ratio = .60 if symbol == "circle" else .72
        entities.append(space.add_ellipse(tuple(center), tuple(radius*axis), ratio, dxfattribs=attrs))
        if symbol == "circle":
            for t in (-.75,-.375,0.,.375,.75):
                reach = math.sqrt(1-t*t)
                line((-reach,ratio*t),(reach,ratio*t))
        else:
            text = space.add_text("#!", dxfattribs={**attrs,"style":"SHEET_TEXT","height":radius*.68})
            text.set_placement(tuple(center),align=TextEntityAlignment.MIDDLE_CENTER)
            entities.append(text)
    return entities


def add_flute_mark(space, part, spec, names, geometry, dimensions, text_height):
    """Return new independent annotation entities and their pre-layout coordinates."""
    flute = _flute_spec(part,spec)
    if flute is None:
        return [], None
    try:
        outline, preferred = _view_contour(part,flute,names,geometry)
        sagitta = max(.002, text_height*.004)
        contour = _outline_segments(outline,sagitta)
        if not len(contour):
            raise ValueError("找不到可核验的楞向标记宿主轮廓。")
        if not flute.get("view") or flute["view"]=="section":
            ends = Counter(tuple(np.round(p,5)) for edge in contour for p in edge)
            if any(n % 2 for n in ends.values()):
                raise ValueError("材料轮廓存在未闭合端点，请核对后再放置楞向标记。")
        excluded = set(outline)
        rest = [e for e in geometry if e not in excluded]
        extra, rectangles = _dimension_obstacles(dimensions,rest,sagitta)
        center, radius = _free_circle(contour,np.concatenate((contour,extra)),rectangles,text_height,preferred)
    except ValueError as exc:
        raise ValueError(f"{part['id']}: {exc}") from exc
    layer = (part.get("layer_prefix") or part["id"]) + "_FLUTE"
    if layer not in space.doc.layers:
        space.doc.layers.new(layer, dxfattribs={"color":7,"linetype":"CONTINUOUS"})
    angle = float(flute["angle_deg"]) % 180. if flute["symbol"] != "omni" else None
    entities = _draw(space,layer,flute["symbol"],angle,center,radius)
    return entities, {"symbol":flute["symbol"],"angle_deg":angle,"basis":flute["basis"],
                     "view":flute.get("view","flat"),"center_mm":center.tolist(),"radius_mm":radius,
                     "layer":layer,"entity_count":len(entities)}
