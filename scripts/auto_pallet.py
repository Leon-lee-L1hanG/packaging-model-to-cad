"""Recognise a whole shipping pallet from STEP assembly names and installed members."""
from collections import defaultdict
import re

from pallet_bom import rectangular_size
from part_categories import packaging_identity


_PALLET = re.compile(r"(?:运输栈板|包装栈板|木栈板|栈板|棧板|木托盘|木制托盘|运输托盘|(?:shipping |wooden )?pallet)(?:[ _-]*(?:总成|组件|装配|assembly|\d+))*",re.I)
_MEMBER = {
    "deck": re.compile(r"(?:木|上|栈板)?(?:面板|铺板)|(?:top |deck )?deck ?board",re.I),
    "foot": re.compile(r"(?:木|栈板)?(?:脚墩|脚块|垫墩)|(?:pallet |support )?block",re.I),
    "rail": re.compile(r"(?:上下|上|下|底|连接)?拉板|底板条|纵梁|滑木|runner|skid|(?:top |bottom )?stringer",re.I),
}
_GENERIC = re.compile(r"(?:open cascade step translator.*|(?:零件|部件|实体|part|solid|body|component|none)?[\s\d._()-]*)",re.I)
_HARDWARE = re.compile(r"螺钉|螺栓|螺母|垫圈|铁钉|手挽扣|\b(?:screw|bolt|nut|washer|nail)\b",re.I)
_TOL = 1e-4


def _node(name):
    return re.sub(r"\.(?:ics|stp|step)$","",name.strip(),flags=re.I)


def _touches(a,b):
    """Two verified axis-aligned boards share a horizontal bearing area."""
    return ((abs(a[5]-b[2])<_TOL or abs(b[5]-a[2])<_TOL)
            and all(min(a[i+3],b[i+3])-max(a[i],b[i])>_TOL for i in (0,1)))


def _connected(members,contact):
    pending = [next(iter(members))]
    remaining = set(members)-set(pending)
    while pending:
        index = pending.pop()
        found = [i for i in remaining if contact(index,i)]
        pending.extend(found)
        remaining.difference_update(found)
    return not remaining


def _support_layers(rows,sizes):
    # An anonymous assembly requires named deck, feet and connecting boards,
    # with a coherent support stack. Names or board proportions alone can
    # also describe stock lying beside the model.
    boards = {i:r["bbox_mm"] for i,r in rows.items()}
    known = defaultdict(set)
    labels = {}
    kinds = defaultdict(list)
    for i,r in rows.items():
        name = r.get("source_product_name","")
        kind = next((k for k,pattern in _MEMBER.items() if pattern.fullmatch(name)),None)
        if kind:
            known[sizes[i]].add((kind,name))
            labels[i]=(kind,name)
        elif not _GENERIC.fullmatch(name):
            return None
    for i,b in boards.items():
        size = sizes[i]
        if not size or any(abs(x-y)>_TOL for x,y in zip(size,sorted((b[j+3]-b[j] for j in range(3)),reverse=True))):
            return None
        if i not in labels:
            if len(known[size])!=1:
                return None
            labels[i]=next(iter(known[size]))
        kind,name=labels[i]
        kinds[kind].append(i)
        if kind!="foot" and (abs((b[5]-b[2])-size[-1])>_TOL or size[-1]>=size[1]-_TOL):
            return None
    deck,feet,rails = (kinds[k] for k in ("deck","foot","rail"))
    if not deck or len(feet)<3 or not rails:
        return None
    top=min(boards[i][2] for i in deck)
    if any(boards[i][5]>top+_TOL or boards[i][5]-boards[i][2]<=max(sizes[j][-1] for j in deck) for i in feet):
        return None
    if any(not any(abs(boards[i][5]-boards[j][2])<_TOL and _touches(boards[i],boards[j])
                   for j in deck+rails) for i in feet):
        return None
    centers = [tuple((boards[i][j]+boards[i][j+3])/2 for j in (0,1)) for i in feet]
    x0,y0=centers[0]
    if not any(abs((x-x0)*(v-y0)-(y-y0)*(u-x0))>_TOL for x,y in centers for u,v in centers):
        return None
    if not _connected(rows,lambda a,b:_touches(boards[a],boards[b])):
        return None
    return {i:name for i,(_,name) in labels.items()}


def _entry_dimensions(rows,names):
    """Dimension a clear fork passage only when the full depth has the same free band."""
    boxes={i:r["bbox_mm"] for i,r in rows.items()}
    feet=[b for i,b in boxes.items() if _MEMBER["foot"].fullmatch(names[i])]
    if not feet:
        return []
    low,high = feet[0][2],feet[0][5]
    if any(abs(b[2]-low)>_TOL or abs(b[5]-high)>_TOL for b in feet):
        return []
    if any(min(b[5],high)-max(b[2],low)>_TOL for i,b in boxes.items() if not _MEMBER["foot"].fullmatch(names[i])):
        return []
    origin=[min(b[j] for b in boxes.values()) for j in range(3)]
    result=[]
    for axis,view in ((0,"front"),(1,"right")):
        intervals=sorted((b[axis],b[axis+3]) for b in feet)
        end=intervals[0][1]
        gaps=[]
        for a,b in intervals[1:]:
            if a>end+_TOL:
                gaps.append((a-end,end,a))
            end=max(b,end)
        if gaps:
            _,a,b=min(gaps)
            result.append({"view":view,"type":"x","p1":[a-origin[axis],low-origin[2]],
                           "p2":[b-origin[axis],low-origin[2]],"row":1})
    if result:
        edge=max(b[3] for b in feet)-origin[0]
        result.append({"view":"front","type":"y","p1":[edge,low-origin[2]],"p2":[edge,high-origin[2]],"row":1})
    return result


def pallet_groups(solids,inventory,excluded_ids):
    """Return whole-pallet job rows; indices use the inventory's one-based order."""
    candidates = defaultdict(dict)
    excluded_ids = set(excluded_ids)
    for row in inventory["solids"]:
        i=row["solid_index"]
        if i in excluded_ids or not row.get("valid",True):
            continue
        name=row.get("source_product_name","")
        paths=row.get("source_assembly_paths") or [[]]
        # Multiple distinct native ancestries for this one instance are ambiguous.
        if len(paths)!=1 or _HARDWARE.search(name):
            continue
        path=tuple(paths[0])
        pallet_at=next((k for k in reversed(range(len(path))) if _PALLET.fullmatch(_node(path[k]))),None)
        if _PALLET.fullmatch(_node(name)):
            key=(True,(*path,name),i)
        elif pallet_at is not None:
            key=(True,path[:pallet_at+1],0)
        else:
            key=(False,path,0)
        candidates[key][i]=row

    result=[]
    for (explicit,path,leaf),rows in candidates.items():
        names={i:r.get("source_product_name","") for i,r in rows.items()}
        if not explicit and not any(_MEMBER["foot"].fullmatch(n) for n in names.values()):
            continue
        if not explicit and any(re.search(r"(?:产品|设备).*托盘|product.*pallet",node,re.I) for node in path):
            continue
        basis="按原生整托名称及构件装配位置归集。" if explicit else "按同一装配分支的面板、脚墩、拉板名称、尺寸及实际承托接触核对。"
        spec={"role":"packaging","name":"栈板","part_category":"pallet","method":"views",
              "quantity":1,"selection_basis":basis}
        paths={i:r.get("source_assembly_paths",[]) for i,r in rows.items()}
        rows={i:r for i,r in rows.items()
              if packaging_identity({**spec,"solid_indices":[i]},names,paths,excluded_ids)[0]}
        if not rows:
            continue
        names={i:names[i] for i in rows}
        spec["solid_indices"]=sorted(rows)
        if leaf:
            result.append(spec)  # A single fused pallet carries an unresolved constituent BOM.
            continue
        sizes = {i:tuple(rectangular_size(solids[i-1]) or ()) for i in rows}
        if explicit:
            bearing = any(_touches(r["bbox_mm"],s["bbox_mm"]) for i,r in rows.items() for j,s in rows.items() if i<j)
            if not bearing or not _connected(rows,lambda a,b:solids[a-1].distance(solids[b-1])<_TOL):
                continue
        else:
            names = _support_layers(rows,sizes)
            if not names:
                continue
            spec["dimensions"] = _entry_dimensions(rows,names)
        groups=defaultdict(list)
        for i,name in names.items():
            # Nonrectangular members with the same name may have different machining.
            label=name if not _GENERIC.fullmatch(name) else "构件"
            groups[(label,sizes[i],0 if sizes[i] else i)].append(i)
        spec["pallet_bom"]={"basis":basis,"rows":[
            {"name":label,"solid_indices":sorted(ids),**({"size_mm":list(size)} if size else {})}
            for (label,size,_),ids in groups.items()]}
        result.append(spec)
    return result
