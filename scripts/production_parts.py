"""Use the on-device carton rules for measured shells. Dimensions are always in mm."""
from math import isclose
import re
import unicodedata

import cadquery as cq

from production_sizes import calculate_production


def normalized(value):
    return unicodedata.normalize("NFKC", str(value or "")).casefold().strip()


def material_code(profile, spec, evidence):
    explicit = spec.get("production_material")
    if explicit:
        return explicit
    if not isinstance(profile, dict) or not isinstance(profile.get("materials"), dict):
        return None
    stock = normalized(spec.get("material"))
    texts = [normalized(label) for label in evidence if label]
    matches = set()
    for text in dict.fromkeys([stock,*texts]):
        spans = []
        for code, row in profile["materials"].items():
            aliases = row.get("aliases", []) if isinstance(row, dict) else None
            if not isinstance(aliases,list) or not all(isinstance(s,str) for s in aliases):
                continue
            for label in [code,*aliases]:
                token = normalized(label)
                if not token:
                    continue
                pattern = r"(?<![a-z0-9])"+re.escape(token)+r"(?![a-z0-9])"
                if re.fullmatch(r"[a-z]{1,4}",token) and text != stock:
                    pattern += r"(?:\s*[- ]?flute\b|\s*[楞坑])"
                spans.extend((m.start(),m.end(),code) for m in re.finditer(pattern,text))
        # Inside a compound stock name, the complete designation wins. Independent
        # mentions of two grades still require clarification.
        matches.update(code for lo,hi,code in spans if not any(
            a<=lo and hi<=b and (a,b)!=(lo,hi) for a,b,_ in spans))
    return matches.pop() if len(matches) == 1 else None


def carton_kind(spec):
    if spec.get("production_kind"):
        return spec["production_kind"]
    name = normalized(spec.get("name"))
    if re.search(r"半[页頁翼]|half[- ]overlap", name):
        return "half_box"
    if re.search(r"全[页頁翼]|全[叠疊]|full[- ]overlap", name):
        return "full_box"
    if re.search(r"天盖|天蓋|上盖|上蓋|top cap|top cover", name):
        return "top_cap"
    if re.search(r"地盖|地蓋|下盖|下蓋|底盖|bottom cap|bottom cover", name):
        return "bottom_cap"
    if spec.get("method") == "sleeve" or re.search(r"围框|圍框|sleeve", name):
        return "sleeve"
    return None


def closed_shell(body):
    """Prove a closed rectangular shell, including wall thickness and internal cavity."""
    from model_geometry import discrepancy, plane_for
    shells = body.Shells()
    if len(shells) != 2 or any(len(s.Faces()) != 6 for s in shells):
        return None
    faces = body.Faces()
    if any(f.geomType() != "PLANE" or len(f.Wires()) != 1 for f in faces):
        return None
    # The source assembly's upright is used only to identify the lid plane.
    # A cube with no evidence of its opening direction needs a datum from the job.
    top = max(faces, key=lambda f: abs(f.normalAt().z))
    if abs(top.normalAt().z) < 1 - 1e-7:
        return None
    plane = plane_for(top)
    local = plane.toLocalCoords(body)
    boxes = sorted((s.BoundingBox() for s in local.Shells()),key=lambda b:b.xlen*b.ylen*b.zlen,reverse=True)
    outer, inner = boxes
    walls = [getattr(inner,ax+"min")-getattr(outer,ax+"min") for ax in "xyz"]
    walls += [getattr(outer,ax+"max")-getattr(inner,ax+"max") for ax in "xyz"]
    sides = [walls[i] for i in (0,1,3,4)]
    if min(walls)<=1e-5 or max(sides)-min(sides)>1e-5:
        return None
    def block(b):
        return cq.Solid.makeBox(b.xlen,b.ylen,b.zlen,(b.xmin,b.ymin,b.zmin))
    if discrepancy(local,block(outer).cut(block(inner)))>max(1e-5,body.Volume()*1e-9):
        return None
    return dict(kind="box",wall_mm=sum(sides)/len(sides),
                outside_mm=[max(outer.xlen,outer.ylen),min(outer.xlen,outer.ylen),outer.zlen],
                inner_mm=[max(inner.xlen,inner.ylen),min(inner.xlen,inner.ylen),inner.zlen])


def shell_plan(body, spec, profile, material):
    from model_geometry import recognize_box, source_note
    kind = carton_kind(spec)
    if not kind or not profile or not material:
        return None
    if kind in ("half_box","full_box"):
        box = closed_shell(body)
        if not box:
            return None
        dims = box["inner_mm"]
    else:
        box = recognize_box(body)
        wanted = "cap" if kind in ("top_cap","bottom_cap") else "sleeve"
        if not box or box["kind"] != wanted:
            return None
        a,b,h = box["outside_mm"]
        t = box["wall_mm"]
        dims = [max(a,b)-2*t,min(a,b)-2*t,h-t if wanted=="cap" else h]
    process = spec.get("process", {})
    args = dict(pieces=process.get("pieces_per_instance"),seam_mm=process.get("seam_mm"))
    confirmed_flap = (kind in ("half_box","full_box") and process.get("confirmed") is True
                      and source_note(process.get("basis")) and process.get("flap_mm") is not None)
    if confirmed_flap:
        args["measured_flaps_mm"] = [process["flap_mm"]]*2
    supplied = spec.get("production_input")
    if supplied:
        if supplied.get("datum") != "body_inner" or kind not in ("top_cap","bottom_cap"):
            raise ValueError("成型矩形件从本件实体实测；配套盖可另指定围框净尺寸基准。")
        dims = supplied["dimensions_mm"]
        args.update(datum="body_inner",body_thickness_mm=supplied["body_thickness_mm"])
    plan = calculate_production(profile,kind,material,dims,**args)
    plan["formed_size_mm"] = box["outside_mm"]
    if confirmed_flap and plan.get("flap_basis")=="measured":
        plan["flap_basis"]="confirmed"
    if "thickness_mm" in plan and not isclose(plan["thickness_mm"],box["wall_mm"],abs_tol=1e-5):
        return {"status":"review","reason":"实测壁厚与本地所选板材的厚度不符。"}
    return plan


def shell_blank(drawing, spec, layers, kind, plan):
    """Draw the representative blank. Its last panel/edge alone absorbs the trim."""
    from model_geometry import slot_width, source_note, write_blank
    from math import isfinite
    piece = plan["pieces"][0]
    w,h = piece["blank_size_mm"]
    f = plan["flap_mm"]
    process = spec.get("process",{})
    slot,slot_source = None,None
    holds = list(plan.get("machine_hold_reasons",[]))
    cap = kind in ("top_cap","bottom_cap")
    sleeve = kind=="sleeve"
    if not sleeve:
        slot,slot_source = slot_width(process,spec.get("_default_slot_mm"),min(*piece["panel_spans_mm"],2*f))
        if slot is None:
            holds.append("已按生产尺寸排布，槽宽和刀口形式待核。")
        elif slot_source=="local_default" and not (process.get("confirmed") is True and source_note(process.get("basis"))):
            holds.append("槽宽已按本机默认值绘制，本件槽型与槽深待核。")
    cut = [(0,0),(w,0),(w,h),(0,h)]
    if cap:
        a,b = piece["panel_spans_mm"]
        x0,x1,y0,y1 = f,f+a,f,f+b
        folds = [((x0,y0),(x0,y1)),((x1,y0),(x1,y1))]
        if slot is None:
            folds += [((x0,y),(x1,y)) for y in (y0,y1)]
        else:
            g = slot/2
            cut = [(0,0),(x0-g,0),(x0-g,y0),(x0+g,y0),(x0+g,0),(x1-g,0),(x1-g,y0),
                   (x1+g,y0),(x1+g,0),(w,0),(w,h),(x1+g,h),(x1+g,y1),(x1-g,y1),(x1-g,h),
                   (x0+g,h),(x0+g,y1),(x0-g,y1),(x0-g,h),(0,h)]
            folds += [((l,y),(r,y)) for y in (y0,y1) for l,r in ((0,x0-g),(x0+g,x1-g),(x1+g,w))]
    else:
        seam = plan["seam_mm"]
        nodes = [seam]
        for span in piece["panel_spans_mm"]:
            nodes.append(nodes[-1]+span)
        folds = [((x,f),(x,h-f)) for x in nodes[:-1]]
        if not sleeve:
            # The tab occupies only the body band. A verified slot width cuts
            # material away at the intermediate wall boundaries on both ends.
            g = slot/2 if slot else 0
            bottom = [(seam,0)]
            for x in nodes[1:-1]:
                if slot:
                    bottom.extend([(x-g,0),(x-g,f),(x+g,f),(x+g,0)])
            bottom.append((w,0))
            cut = [(0,f),(seam,f),*bottom,*[(x,h-y) for x,y in reversed(bottom)],(seam,h-f),(0,h-f)]
            folds += [((left+(g if i else 0),y),(right-(g if i<len(nodes)-2 else 0),y))
                      for y in (f,h-f) for i,(left,right) in enumerate(zip(nodes,nodes[1:]))]
    if not all(isfinite(v) for pt in cut for v in pt):
        raise ValueError("生产展开有无效坐标。")
    side = process.get("seam_side","left")
    if not cap and side not in ("left","right"):
        raise ValueError("接舌位置应为 left 或 right。")
    if not cap and side == "right":
        cut = [(w-x,y) for x,y in reversed(cut)]
        folds = [((w-a[0],a[1]),(w-b[0],b[1])) for a,b in folds]
    write_blank(drawing,cut,folds,layers)
    info = dict(production_status="calculated",production_kind=kind,production_mm=plan["production_mm"],
                size_mm=[w,h], blank_size_mm=[w,h], one_piece_size_mm=plan["one_piece_size_mm"],
                applied_panel_spans_mm=piece["panel_spans_mm"],pieces_per_instance=len(plan["pieces"]),
                thickness_mm=plan["thickness_mm"],holes=0,stock_warning=plan["stock_warning"],
                template_confirmed=not holds,compensation_recorded=True,basis="按本机工艺换算本件实测尺寸。",process_basis="本机生产工艺")
    if not cap:
        info.update(seam_mm=plan["seam_mm"],seam_side=side)
    if not sleeve:
        info.update(flap_mm=f)
        if slot is not None:
            info.update(slot_mm=slot,slot_source=slot_source,slot_count=4 if cap else 2*(len(piece["panel_spans_mm"])-1))
    if "flap_basis" in plan:
        info["flap_basis"]=plan["flap_basis"]
    if holds:
        info["machine_hold_reasons"]=holds
    return info
