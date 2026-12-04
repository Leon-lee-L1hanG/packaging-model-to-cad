"""Per-pallet component quantities and the editable shop-drawing parts list."""
import math
from collections import Counter
from functools import lru_cache

from ezdxf.enums import TextEntityAlignment
from ezdxf.fonts import fonts
from part_categories import part_category


BOM_LAYER = "PALLET_BOM"
HEADERS = ("序号", "代号", "名称", "数量", "材料", "备注")
COLUMN_WIDTHS = (8., 30., 30., 12., 30., 30.)
TEXT_MM = 3.5
HEADER_MM = 14.
ROW_MM = 7.
LINE_PITCH = 4.8


def rectangular_size(solid):
    """Return edge lengths for a rectangular solid, including arbitrary orientations."""
    faces, edges = solid.Faces(), solid.Edges()
    if (len(faces) != 6 or len(edges) != 12 or len(solid.Vertices()) != 8
            or any(f.geomType() != "PLANE" or len(f.Edges()) != 4 for f in faces)
            or any(e.geomType() != "LINE" for e in edges)):
        return None
    corner = solid.Vertices()[0].Center()
    sides = []
    for edge in edges:
        a, b = edge.startPoint(), edge.endPoint()
        if (a-corner).Length < 1e-6:
            sides.append(b-a)
        elif (b-corner).Length < 1e-6:
            sides.append(a-b)
    if len(sides) != 3:
        return None
    axes = [side.normalized() for side in sides]
    if any(abs(axis.dot(other)) > 1e-7 for i,axis in enumerate(axes) for other in axes[i+1:]):
        return None
    size = sorted([side.Length for side in sides], reverse=True)
    if not math.isclose(math.prod(size), solid.Volume(), rel_tol=1e-8, abs_tol=1e-6):
        return None
    if any(not any(abs((e.endPoint()-e.startPoint()).normalized().dot(axis))>1-1e-9 for axis in axes)
           for e in edges):
        return None
    return [round(value, 6) for value in size]


def unresolved_bom():
    return {"basis":"模型未给出可核实的构件清单", "rows":[
        {"item":1, "name":"构件待核", "quantity":None, "code":"", "material":"",
         "size_mm":None, "remark":"规格、用量待核", "solid_indices":[]}]}


def _model_inventory(solids, total_members):
    # A single body can be the fused pallet. Its outer dimensions do not
    # establish the quantities or dimensions of its constituent boards.
    if total_members==1:
        return unresolved_bom()
    groups={}
    for i,solid in solids.items():
        size=rectangular_size(solid)
        key=tuple(size) if size else i
        groups.setdefault(key,[]).append(i)
    rows=[]
    for item,(key,indices) in enumerate(groups.items(),1):
        measured=isinstance(key,tuple)
        rows.append({"item":item, "name":"规格组" if measured else "构件待核",
                     "code":"", "quantity":len(indices), "material":"",
                     "size_mm":list(key) if measured else None,
                     "remark":"材质、工艺待核" if measured else "规格、工艺待核",
                     "solid_indices":indices})
    return {"basis":"模型实体清点；规格组按实测矩形料尺寸统计，生产件身份待核。","rows":rows}


def _dimensions(value):
    if (not isinstance(value,(tuple,list)) or len(value)!=3 or
            any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in value)):
        raise ValueError("栈板明细的 size_mm 应为长、宽、厚三个正数，单位 mm。")
    return list(value)


def _text(row, key):
    value=row.get(key,"")
    if not isinstance(value,str):
        raise ValueError(f"栈板明细的 {key} 应为文字。")
    value=" ".join(value.split())
    if any(ord(ch)<32 for ch in value):
        raise ValueError("明细单元格含控制字符。")
    return value


def _checked_geometry(solids, indices, size, row, same_shape):
    measured = [rectangular_size(solids[i]) for i in indices]
    if all(m is not None for m in measured):
        if any(any(abs(a-b)>1e-4 for a,b in zip(m,measured[0])) for m in measured[1:]):
            raise ValueError("共用栈板明细行的实体尺寸不同，请拆行。")
        if size and any(abs(a-b)>1e-4 for a,b in zip(sorted(size,reverse=True),measured[0])):
            raise ValueError("栈板明细规格与实测矩形料不符，请核对规格或实体索引。")
        return size or measured[0]
    # A hole or rabbet is sufficient to prevent two equal-sized pieces from
    # sharing a row. Carry out the same full-solid check as the views workflow.
    angles=row.get("rotations_z_deg",[0]*len(indices))
    if (not isinstance(angles,list) or len(angles)!=len(indices) or
            any(type(v) not in (int,float) or not math.isfinite(v) for v in angles) or angles[0]!=0):
        raise ValueError("栈板明细的 rotations_z_deg 应与实体逐一对应，首项为零。")
    first=solids[indices[0]]
    for i,angle in zip(indices[1:],angles[1:]):
        member=solids[i]
        if angle:
            member=member.rotate((0,0,0),(0,0,1),angle)
        aligned=member.translate(first.Center()-member.Center())
        if same_shape(aligned,first)>max(1e-5,first.Volume()*1e-9):
            raise ValueError("归入同一栈板明细行的实体有不同加工特征，请拆行。")
    return size


def _legacy_components(components, solids, same_shape):
    """Use directly mapped manufacturing details of this pallet; leave competing claims unresolved."""
    candidates=[]
    for part in components:
        if (not isinstance(part,dict) or part.get("role")!="packaging" or part.get("assembly_reference")
                or part_category(part)!="carton" or not isinstance(part.get("name"),str)
                or not part["name"].strip()):
            continue
        indices=part.get("solid_indices")
        if (not isinstance(indices,list) or not indices or any(type(i) is not int for i in indices)
                or len(indices)!=len(set(indices)) or not set(indices)<solids.keys()
                or part.get("quantity",len(indices))!=len(indices)
                or (len(indices)>1 and not part.get("group_basis"))):
            continue
        candidates.append(part)
    claims=Counter(i for part in candidates for i in part["solid_indices"])
    rows=[]
    used=set()
    for part in candidates:
        indices=part["solid_indices"]
        if any(claims[i]!=1 for i in indices):
            continue
        angles=part.get("representative_rotations_z_deg")
        try:
            size=_checked_geometry(solids,indices,None,{"rotations_z_deg":angles} if angles else {},same_shape)
        except ValueError:
            # The old job could contain a subassembly, rather than instances
            # of one stock item. It cannot supply a per-piece BOM quantity.
            continue
        rows.append({"item":len(rows)+1, "code":"", "name":part["name"].strip(),
                     "quantity":len(indices), "material":_text(part,"material"),
                     "size_mm":size, "remark":"" if size else "规格待核","solid_indices":indices})
        used.update(indices)
    return rows,used


def make_pallet_bom(spec, solids, same_shape, components=()):
    raw=spec.get("pallet_bom")
    if raw is None:
        known,used=_legacy_components(components,solids,same_shape)
        inventory=_model_inventory({i:s for i,s in solids.items() if i not in used},len(solids))
        if known:
            inventory["basis"]="已归入本托的有效分件记录；其余规格组按模型清点。"
            inventory["rows"]=known+inventory["rows"]
            for pos,row in enumerate(inventory["rows"],1):
                row["item"]=pos
        return inventory
    if not isinstance(raw,dict) or not isinstance(raw.get("rows"),list) or not raw["rows"]:
        raise ValueError("pallet_bom 应包含非空 rows 和明细来源 basis。")
    basis=_text(raw,"basis")
    if not basis:
        raise ValueError("填写栈板明细来源 basis，如原生零件树或确认的工艺明细。")
    rows=[]
    used=set()
    items=set()
    for pos,row in enumerate(raw["rows"],1):
        if not isinstance(row,dict):
            raise ValueError("栈板明细每行应为独立记录。")
        item=row.get("item",pos)
        if type(item) is not int or item<1 or item in items:
            raise ValueError("栈板明细序号应为不重复的正整数。")
        items.add(item)
        indices=row.get("solid_indices",[])
        if ("solid_indices" in row and not indices or not isinstance(indices,list)
                or any(type(i) is not int or i not in solids for i in indices)
                or len(indices)!=len(set(indices)) or used.intersection(indices)):
            raise ValueError("栈板明细实体必须属于本托、逐项唯一且只计一次。")
        used.update(indices)
        quantity=row.get("quantity",len(indices))
        if type(quantity) is not int or quantity<=0 or (indices and quantity!=len(indices)):
            raise ValueError("每托构件数量须为正整数，并与该行引用的实体数一致。")
        size=_dimensions(row["size_mm"]) if row.get("size_mm") is not None else None
        if indices:
            size=_checked_geometry(solids,indices,size,row,same_shape)
        name=_text(row,"name")
        if not name:
            raise ValueError("请给栈板明细行填写部件名称，名称未知可明确写待核。")
        rows.append({"item":item,"code":_text(row,"code"),"name":name,"quantity":quantity,
                     "material":_text(row,"material"),"remark":_text(row,"remark"),
                     "size_mm":size,"solid_indices":indices})
    if used and used!=set(solids):
        raise ValueError(f"栈板明细未覆盖本托实体 {sorted(set(solids)-used)}。")
    return {"basis":basis,"rows":sorted(rows,key=lambda r:r["item"])}


def _cells(row):
    spec="×".join(f"{x:g}" for x in row["size_mm"]) if row["size_mm"] else ""
    if not spec and not row["remark"]:
        spec="规格待核"
    return (str(row["item"]),row["code"],row["name"],
            str(row["quantity"]) if row["quantity"] is not None else "",
            row["material"]," ".join(filter(None,(spec,row["remark"]))))


@lru_cache(maxsize=2)
def _font(height):
    return fonts.make_font("simsun.ttc",height,.667)


def _wrap(text, width):
    lines=[]
    line=""
    for char in text:
        if line and _font(TEXT_MM).text_width(line+char)>width-2.:
            lines.append(line.rstrip())
            line=""
        line+=char
    return lines+[line.rstrip()]


def _rows(table):
    yield [[h] for h in HEADERS], HEADER_MM
    for row in table["rows"]:
        cells=[_wrap(value,width) for value,width in zip(_cells(row),COLUMN_WIDTHS)]
        yield cells,ROW_MM+(max(map(len,cells))-1)*LINE_PITCH


def bom_size(table):
    return sum(COLUMN_WIDTHS),sum(height for _,height in _rows(table))


def draw_bom(layout,table,origin,scale=1,*,bordered_by_frame=False):
    """Draw the six-column table upwards from its bottom left, header first."""
    if BOM_LAYER not in layout.doc.layers:
        layout.doc.layers.new(BOM_LAYER,dxfattribs={"color":7,"linetype":"CONTINUOUS"})
    x0,y0=origin
    width,height=bom_size(table)
    attrs={"layer":BOM_LAYER, "color":7}
    entities=[]
    def line(x1,y1,x2,y2):
        entities.append(layout.add_line((x0+x1*scale,y0+y1*scale),
                                        (x0+x2*scale,y0+y2*scale),dxfattribs=attrs))
    x=0.
    for column in COLUMN_WIDTHS:
        line(x,0,x,height)
        x+=column
    y=0.
    if not bordered_by_frame:
        # A table above the title shares its bottom with the title's top
        # and its right edge with the frame's inner border.
        line(x,0,x,height)
        line(0,0,width,0)
    for row_no,(cells,row_height) in enumerate(_rows(table)):
        x=0.
        for lines,column in zip(cells,COLUMN_WIDTHS):
            for index,label in enumerate(lines):
                if label:
                    middle=y+row_height*.5+(len(lines)*.5-index-.5)*LINE_PITCH
                    cap=5. if row_no==0 else TEXT_MM
                    text_width=.667*min(1.,(column-1.6)/max(_font(cap).text_width(label),.01))
                    text=layout.add_text(label,dxfattribs={**attrs,"style":"SHEET_DIM_TEXT","height":cap*scale,"width":text_width})
                    start,align=(column*.5,TextEntityAlignment.MIDDLE_CENTER) if row_no==0 else (1.,TextEntityAlignment.MIDDLE_LEFT)
                    text.set_placement((x0+(x+start)*scale,y0+middle*scale),align=align)
                    entities.append(text)
            x+=column
        y+=row_height
        line(0,y,width,y)
    return entities
