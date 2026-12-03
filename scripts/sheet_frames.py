"""Arrange reviewed model-space pages at one size, without scaling part geometry."""
from bisect import bisect_left
import math

from ezdxf import bbox, zoom
from ezdxf.math import Matrix44

from sheet_layouts import FRAME_LAYERS, add_sheet_layouts


PAPER_W, PAPER_H = 297., 210.


def _groups(doc, sheets):
    """Assign entities to their original page before any page is moved."""
    result = {s["id"]: [] for s in sheets}
    boundaries = [s["frame_mm"] for s in sheets]
    right_edges = [b[2] for b in boundaries]
    if any(a[2] >= b[0] for a,b in zip(boundaries,boundaries[1:])):
        raise ValueError("图框须在模型空间中从左到右独立排列。")
    for entity in doc.modelspace():
        bounds = bbox.extents([entity])
        if not bounds.has_data:
            raise ValueError(f"无法确定图元 {entity.dxf.handle} 所属的图框。")
        x = bounds.center.x
        index = bisect_left(right_edges, x-1e-6)
        if index>=len(boundaries) or x<boundaries[index][0]-1e-6:
            raise ValueError(f"图元 {entity.dxf.handle} 位于已知图框之外。")
        result[sheets[index]["id"]].append(entity)
    return result


def _paper_transform(old_x, old_y, new_x, old_scale, scale):
    return Matrix44.chain(Matrix44.translate(-old_x,-old_y,0),
                          Matrix44.scale(scale/old_scale),
                          Matrix44.translate(new_x,0,0))


def reframe_sheets(doc, sheets, *, keep_ids=None, minimum_frame_mm=None):
    """Reflow a skill-generated drawing. Return new sheet records in requested order.

    All part geometry, native dimensions and view labels move by translation alone.
    Optional minimum_frame_mm is a pair of model-space millimetres. Preserve the
    landscape A4 aspect ratio, using the smallest common scale that fits all pages.
    """
    sheets = list(sheets)
    by_id = {s["id"]:s for s in sheets}
    keys = list(by_id) if keep_ids is None else list(keep_ids)
    if len(sheets)!=len(by_id) or not keys or len(keys)!=len(set(keys)) or set(keys)-by_id.keys():
        raise ValueError("排版需要有序、唯一的有效图幅 ID。")
    scale = 0.
    if minimum_frame_mm is not None:
        if (not isinstance(minimum_frame_mm,(list,tuple)) or len(minimum_frame_mm)!=2 or
                any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in minimum_frame_mm)):
            raise ValueError("minimum_frame_mm 须为两个以毫米为单位的正数。")
        scale = max(minimum_frame_mm[0]/PAPER_W, minimum_frame_mm[1]/PAPER_H)
    groups = _groups(doc, sheets)
    pages = []
    for key in keys:
        s = by_id[key]
        x0,y0,x1,y1 = s["frame_mm"]
        old_scale = (y1-y0)/PAPER_H
        if old_scale<=0 or not math.isclose(x1-x0,PAPER_W*old_scale,abs_tol=1e-4):
            raise ValueError("已有图框的比例须与横幅模板一致。")
        entities = groups[key]
        notes = [e for e in entities if e.dxf.layer=="INFO" and e.dxftype()=="MTEXT"]
        if len(notes)!=1:
            raise ValueError(f"{key} 图形旁需有一个可编辑的制造说明文本。")
        note = notes[0]
        frame = [e for e in entities if e.dxf.layer in FRAME_LAYERS]
        figure = [e for e in entities if e.dxf.layer not in FRAME_LAYERS and e is not note]
        bounds = bbox.extents(figure)
        if not bounds.has_data:
            raise ValueError(f"{key} 图幅缺少分件图形。")
        note_width = max(note.dxf.width, bbox.extents([note]).size.x)/old_scale
        available = PAPER_W-28.-7.-note_width
        if available<=0:
            raise ValueError(f"{key} 制造说明占满图幅宽度。")
        scale = max(scale, old_scale, bounds.size.x/available, bounds.size.y/(196.-47.))
        pages.append((s,old_scale,note,frame,figure,bounds,available,note_width))

    removed_blocks = set()
    for key in by_id.keys()-set(keys):
        for entity in groups[key]:
            if entity.dxftype()=="DIMENSION" and entity.dxf.hasattr("geometry"):
                removed_blocks.add(entity.dxf.geometry)
            doc.modelspace().delete_entity(entity)
    if removed_blocks:
        # AutoCAD may use an anonymous dimension block more than once.
        in_use = {e.dxf.get("geometry") for e in doc.query("DIMENSION")}
        in_use.update(e.dxf.name for e in doc.query("INSERT"))
        for name in removed_blocks-in_use:
            if name.upper().startswith("*D") and name in doc.blocks:
                doc.blocks.delete_block(name,safe=False)

    result = []
    for number,(s,old_scale,note,frame,figure,bounds,available,note_width) in enumerate(pages,1):
        width, height = PAPER_W*scale, PAPER_H*scale
        x = (number-1)*(width+max(height*.06,10.))
        x0,y0 = s["frame_mm"][:2]
        matrix = _paper_transform(x0,y0,x,old_scale,scale)
        for entity in frame:
            if entity.dxftype()=="MTEXT" and entity.dxf.layer=="TITLE_VALUES":
                p = entity.dxf.insert
                u,v = (p.x-x0)/old_scale,(p.y-y0)/old_scale
                if abs(u-278.3)<1e-4:
                    if abs(v-19)<1e-4:
                        entity.text = str(len(pages))
                    elif abs(v-13)<1e-4:
                        entity.text = str(number)
            entity.transform(matrix)
        dx = x+(14.+available*.5)*scale - bounds.center.x
        dy = ((47.+196.)*.5)*scale - bounds.center.y
        shift = Matrix44.translate(dx,dy,0.)
        for entity in figure:
            entity.transform(shift)
        # Keep the note entirely to the right of the figure, with a constant
        # paper-space type size and a reserved clear band above the title grid.
        old_insert = note.dxf.insert
        note_bottom = bbox.extents([note]).extmin.y
        note_depth = (old_insert.y-note_bottom)/old_scale
        note_top = max(bounds.extmax.y+dy, (47.+note_depth)*scale)
        note.transform(Matrix44.chain(Matrix44.translate(-old_insert.x,-old_insert.y,0.),
                                      Matrix44.scale(scale/old_scale),
                                      Matrix44.translate(x+(PAPER_W-14.-note_width)*scale,note_top,0.)))
        title = s["title_mm"]
        p,q = matrix.transform((title[0],title[1],0)),matrix.transform((title[2],title[3],0))
        tx,ty = s["translation_mm"]
        result.append({**s, "frame_mm":[x,0.,x+width,height], "title_mm":[p.x,p.y,q.x,q.y],
                       "translation_mm":[tx+dx,ty+dy],
                       "figure_bounds_mm":[bounds.extmin.x+dx,bounds.extmin.y+dy,
                                           bounds.extmax.x+dx,bounds.extmax.y+dy],
                       "note_block":{**s["note_block"],"handle":note.dxf.handle},
                       "dimension_paper_height_mm":s["dimension_text_height_mm"]/scale})
    add_sheet_layouts(doc, result)
    zoom.extents(doc.modelspace(),factor=1.03)
    return result
