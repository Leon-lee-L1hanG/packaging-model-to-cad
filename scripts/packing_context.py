"""Use verified carton, product and liner relationships to recognize unnamed spacer layers."""
import math
import re
from functools import lru_cache
from itertools import permutations

import cadquery as cq


_GENERIC = re.compile(r"(?:零件|部件|实体|长方体|part|solid|body|shape|component|block|box|none|unnamed)[ ()_.\d-]*|[\d._-]+", re.I)
_CONTACT_MM = 0.05


def _extent(boxes):
    return tuple(fn(b[i] for b in boxes) for i,fn in enumerate((min,min,min,max,max,max)))


def _intersects_boxes(a,b,tolerance=0.):
    return all(min(a[i+3],b[i+3]) + tolerance >= max(a[i],b[i]) for i in range(3))


def _cuboid(shape,box):
    dims=[box[i+3]-box[i] for i in range(3)]
    return (min(dims)>_CONTACT_MM and len(shape.Vertices())==8 and len(shape.Faces())==6 and
            all(f.geomType()=="PLANE" and len(f.Edges())==4 for f in shape.Faces()) and
            math.isclose(shape.Volume(),math.prod(dims),rel_tol=1e-6))


def _locating_faces(shape):
    faces=[]
    for face in shape.Faces():
        if face.geomType()!="PLANE":
            continue
        normal=face.normalAt().toTuple()
        axis=max(range(3),key=lambda k:abs(normal[k]))
        if abs(normal[axis])>=1.-1e-7:
            faces.append((axis,1 if normal[axis]>0 else -1,face.Center().toTuple()[axis],face))
    return faces


def _carton_plane(shapes, references):
    """Align perpendicular planes of real panels, keeping the nearest drawing axes."""
    directions = []
    for i in sorted(references):
        for face in shapes[i].Faces():
            if face.geomType() != "PLANE":
                continue
            normal = face.normalAt()
            for entry in directions:
                if abs(normal.dot(entry[1])) > 1 - 1e-8:
                    entry[0] += face.Area()
                    break
            else:
                directions.append([face.Area(), normal])
    directions.sort(key=lambda entry: entry[0], reverse=True)
    if not directions:
        return None
    primary = directions[0][1]
    secondary = next((n for _, n in directions if abs(n.dot(primary)) < 1e-8), None)
    if secondary is None:
        return None
    axes = [primary, secondary, primary.cross(secondary).normalized()]
    x, _, z = max(permutations(axes), key=lambda p: abs(p[0].x)+abs(p[1].y)+abs(p[2].z))
    if abs(x.x) > 1 - 1e-12 and abs(z.z) > 1 - 1e-12:
        return None
    return cq.Plane((0, 0, 0), xDir=x if x.x >= 0 else -x, normal=z if z.z >= 0 else -z)


def classify_surrounding(solids, inventory, *, product_ids, carton_ids, packaging_ids, hardware_ids=()):
    """Return inserts, unresolved and assembly notes keyed by one-based STEP solid index.

    Input role IDs must come from the current assembly. Only a rectangular spacer
    stack between a product envelope and an actual carton face can be inferred.
    Board grade, bonding, process compensation and proposed cuts are not inferred.
    """
    shapes={i:(s if isinstance(s,cq.Shape) else cq.Shape.cast(s)) for i,s in enumerate(solids,1)}
    rows={r["solid_index"]:r for r in inventory["solids"]}
    boxes={i:r["bbox_mm"] for i,r in rows.items()}
    products,carton,boards,hardware=map(set,(product_ids,carton_ids,packaging_ids,hardware_ids))
    boards-=products|carton|hardware
    plane = _carton_plane(shapes,carton or boards) if boards and (hardware or carton) else None
    if plane is not None:
        from step_inventory import _bounds
        shapes = {i:plane.toLocalCoords(s) for i,s in shapes.items()}
        boxes = {i:_bounds(s.wrapped) for i,s in shapes.items()}
    unused=rows.keys()-(products|carton|boards|hardware)
    result={"inserts":{},"unresolved":{},"notes":{}}

    @lru_cache(maxsize=None)
    def solid_box(i):
        return _cuboid(shapes[i],boxes[i])

    for i in sorted(boards):
        if not solid_box(i):
            continue
        box=boxes[i]
        dims=sorted((box[k+3]-box[k],k) for k in range(3))
        thickness,axis=dims[0]
        if thickness*2>dims[1][0]:
            continue
        notes=[]
        for j in sorted(hardware):
            if not _intersects_boxes(box,boxes[j]):
                continue
            overlap=shapes[i].intersect(shapes[j])
            if not overlap.Solids() or overlap.Volume()<1e-4:
                continue
            b=overlap.BoundingBox()
            depth=(b.xlen,b.ylen,b.zlen)[axis]
            if depth<=_CONTACT_MM:
                continue
            text=f"模型为无孔整板。装配配件与本板沿厚度相交约 {depth:.3f}".rstrip("0").rstrip(".")+" mm，装配让位尺寸待核。"
            if text not in notes:
                notes.append(text)
        if notes:
            result["notes"][i]=notes
    for i in sorted(unused):
        result["unresolved"][i]="现有装配归属和几何定位不足以识别该件为包装。"
    if not products or not carton or not boards:
        return result
    product=_extent([boxes[i] for i in products])
    enclosure=_extent([boxes[i] for i in carton])
    if not all(enclosure[k]-_CONTACT_MM<=product[k] and product[k+3]<=enclosure[k+3]+_CONTACT_MM for k in range(3)):
        return result

    @lru_cache(maxsize=None)
    def faces(i):
        return _locating_faces(shapes[i])

    @lru_cache(maxsize=None)
    def contact(i,j,axis,sign):
        if not _intersects_boxes(boxes[i],boxes[j],_CONTACT_MM):
            return 0.
        # Parallel planes can differ slightly after a CAD export. Measure
        # coincident face area after aligning only that small normal offset.
        total=0.
        for k,s,z,face in faces(i):
            if (k,s)!=(axis,sign):
                continue
            for k2,s2,z2,other in faces(j):
                if (k2,s2)!=(k,-s) or abs(z-z2)>_CONTACT_MM:
                    continue
                shift=[0.,0.,0.]
                shift[k]=z-z2
                aligned=other.translate(shift) if abs(z-z2)>1e-8 else other
                total+=sum(f.Area() for f in face.intersect(aligned).Faces())
        return total

    for axis in range(3):
        transverse=[k for k in range(3) if k!=axis]
        for sign in (1,-1):
            face_end=axis+(3 if sign==1 else 0)
            face_in=axis+(0 if sign==1 else 3)
            candidates={}
            for i in sorted(unused-result["inserts"].keys()):
                label=str(rows[i].get("source_product_name") or "").strip()
                if label and not _GENERIC.fullmatch(label):
                    continue
                b=boxes[i]
                if not all(enclosure[k]-_CONTACT_MM<=b[k] and b[k+3]<=enclosure[k+3]+_CONTACT_MM for k in range(3)):
                    continue
                if sign*(b[face_in]-product[face_end]) < -_CONTACT_MM:
                    continue
                dims=[b[k+3]-b[k] for k in range(3)]
                overlap=[min(b[k+3],product[k+3])-max(b[k],product[k]) for k in transverse]
                if any(v<=_CONTACT_MM for v in overlap) or not solid_box(i):
                    continue
                # A loose accessory that only occupies a small corner is
                # ambiguous even when its bounds happen to touch the cover.
                if max(dims[k]/(enclosure[k+3]-enclosure[k]) for k in transverse)<.8:
                    continue
                lateral={j for j in boards if any(contact(i,j,k,s)>1. for k in transverse for s in (-1,1))}
                if lateral:
                    candidates[i]=(dims,lateral)
            if not candidates:
                continue
            caps={i:{j for j in carton if contact(i,j,axis,sign)>=.05*math.prod(d[k] for k in transverse)}
                  for i,(d,_) in candidates.items()}
            inner_contacts={i:sorted(j for j in boards|products if contact(i,j,axis,-sign)>1.)
                            for i in candidates if abs(boxes[i][face_in]-product[face_end])<=_CONTACT_MM}
            inner={i for i in inner_contacts if inner_contacts[i]}
            outer={i for i in candidates if caps[i]}
            # Only broad opposing faces can pass evidence from one layer to the next.
            # Require an unbroken chain in this axis, touching both bounding sides.
            pairs=[]
            for i,(d,_) in candidates.items():
                for j,(d2,_) in candidates.items():
                    if i==j or abs(boxes[i][face_end]-boxes[j][face_in])>_CONTACT_MM:
                        continue
                    required=.7*min(math.prod(ds[k] for k in transverse) for ds in (d,d2))
                    if contact(i,j,axis,sign)>=required:
                        pairs.append((i,j))
            def reachable(starts,links):
                found=set(starts)
                for _ in candidates:
                    expanded=found|{j for i,j in links if i in found}
                    if expanded==found:
                        break
                    found=expanded
                return found
            accepted=reachable(inner,pairs)&reachable(outer,[(j,i) for i,j in pairs])
            location=("右侧","后侧","顶部")[axis] if sign>0 else ("左侧","前侧","底部")[axis]
            for i in sorted(accepted):
                dims,lateral=candidates[i]
                neighbors=sorted({k for pair in pairs if i in pair for k in pair if k!=i and k in accepted})
                close=sorted(caps[i])
                name=location+("衬板" if min(dims)*3 <= sorted(dims)[1] else "衬块")
                if neighbors:
                    name=location+("外层" if i in outer else "内层" if i in inner else "中间层")+"衬板"
                proof=(f"实体 {i} 为完整矩形件，位于产品包络外的{location}，与已识别的内衬实体 {sorted(lateral)} 面接触。"
                       f"沿该方向的连续接触层在内侧与产品或定位包装件贴合，在外侧与箱片贴合。")
                if neighbors:
                    proof+=f"与相邻实体 {neighbors} 的相对大面实际贴合。"
                if close:
                    proof+=f"直接接触的箱片为 {close}。"
                if i in inner_contacts and inner_contacts[i]:
                    proof+=f"内侧直接贴合实体 {inner_contacts[i]}。"
                result["inserts"][i]=dict(name=name,size_mm=dims,basis=proof,retaining_board_ids=sorted(lateral),
                                           adjacent_layer_ids=neighbors,carton_contact_ids=close,
                                           inner_contact_ids=inner_contacts.get(i,[]))
                del result["unresolved"][i]
    return result
