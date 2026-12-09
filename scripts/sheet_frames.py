"""Fit a model-space frame to each part without scaling the part geometry."""
import math
from statistics import median

from ezdxf import bbox, zoom
from ezdxf.math import Matrix44

from sheet_layouts import FRAME_LAYERS, add_sheet_layouts, column_scales, content_layout, is_frame_border, _fit
from part_categories import category_from_note, part_category


PAPER_W, PAPER_H = 297., 210.
MAX_FRAME_RATIO = 1.65
VIEW_NAMES = {"主视","主视图","俯视","俯视图","右视","右视图","轴测","轴测图","轴测总视图",
              "FRONT","TOP","RIGHT","ISOMETRIC"}


def _groups(doc, sheets):
    """Assign entities to their original page before any page is moved."""
    result = {s["id"]: [] for s in sheets}
    boundaries = [(s["id"],s["frame_mm"]) for s in sheets]
    for index, (_, a) in enumerate(boundaries):
        if any(a[0]<=b[2] and b[0]<=a[2] and a[1]<=b[3] and b[1]<=a[3]
               for _,b in boundaries[index+1:]):
            raise ValueError("模型空间各图框须互相分离。")
    for entity in doc.modelspace():
        bounds = bbox.extents([entity])
        if not bounds.has_data:
            raise ValueError(f"无法确定图元 {entity.dxf.handle} 所属的图框。")
        x, y = bounds.center.x, bounds.center.y
        owner = next((key for key,(x0,y0,x1,y1) in boundaries
                      if x0-1e-6<=x<=x1+1e-6 and y0-1e-6<=y<=y1+1e-6), None)
        if owner is None:
            raise ValueError(f"图元 {entity.dxf.handle} 位于已知图框之外。")
        result[owner].append(entity)
    return result


def _paper_transform(old_x, old_y, new_x, new_y, old_scale, scale):
    return Matrix44.chain(Matrix44.translate(-old_x,-old_y,0),
                          Matrix44.scale(scale/old_scale),
                          Matrix44.translate(new_x,new_y,0))


def _measure_sheet(s, entities, category, note):
    x0,y0,x1,y1 = s["frame_mm"]
    old_scale = (y1-y0)/PAPER_H
    if old_scale<=0 or not math.isclose(x1-x0,PAPER_W*old_scale,abs_tol=1e-4):
        raise ValueError("已有图框的比例须与横幅模板一致。")
    frame = [e for e in entities if e.dxf.layer in FRAME_LAYERS]
    figure = [e for e in entities if e.dxf.layer not in FRAME_LAYERS and
              e.dxf.layer!="PALLET_BOM" and e is not note]
    bounds = bbox.extents(figure)
    if not bounds.has_data:
        raise ValueError(f"{s['id']} 图幅缺少分件图形。")
    table = s.get("pallet_bom")
    table_size = None
    if category=="pallet":
        from pallet_bom import unresolved_bom, bom_size
        if table is None:
            table = unresolved_bom()
        table_size = bom_size(table)
    note_bounds = bbox.extents([note])
    # Recover the physical lettering of either a first draft or a previously
    # reflowed note. The outer frame can have a different model-space scale.
    note_scale = note.dxf.char_height/s["note_block"]["paper_height_mm"]
    nw,nh = note_bounds.size.x/note_scale,note_bounds.size.y/note_scale
    note_fit,table_scale = column_scales(nw,nh,table_size)
    layout_args = (bounds.size.x,bounds.size.y,nw*note_fit,nh*note_fit)
    rect,*_ = content_layout(*layout_args,table_size=table_size,table_scale=table_scale)
    natural = max(s["dimension_text_height_mm"]/s.get("dimension_target_paper_mm",4.5),
                  1./_fit(rect,bounds.size.x,bounds.size.y))
    return dict(frame=frame,figure=figure,bounds=bounds,old_scale=old_scale,table=table,
                table_size=table_size,table_scale=table_scale,note_bounds=note_bounds,note_scale=note_scale,note_fit=note_fit,
                layout_args=layout_args,natural=natural)


def _balanced_scales(measures):
    natural = [m["natural"] for m in measures]
    smallest,largest = min(natural),max(natural)
    if largest<=smallest*MAX_FRAME_RATIO:
        return list(zip(natural,natural))
    # Decouple the model legend from viewport magnification first: otherwise
    # the biggest page scales up its legend and table along with its geometry.
    annotation = math.sqrt(median(natural)*largest)
    needed=[]
    for m in measures:
        w,h,nw,nh=m["layout_args"]
        def fits(factor):
            rect,*_ = content_layout(w,h,nw,nh,frame_factor=factor,table_size=m["table_size"],table_scale=m["table_scale"])
            return _fit(rect,w,h)*annotation>=1.
        low,high=1.,max(1.,m["natural"]/annotation)
        if not fits(low):
            while not fits(high):
                high*=2.
            for _ in range(20):
                mid=(low+high)*.5
                if fits(mid):
                    high=mid
                else:
                    low=mid
        else:
            high=low
        needed.append(high*annotation)
    biggest = max(needed)
    floor = max(min(needed),biggest/MAX_FRAME_RATIO)
    return [(max(required,floor+(biggest-floor)*(n-smallest)/(largest-smallest)),annotation)
            for required,n in zip(needed,natural)]


def reframe_sheets(doc, sheets, *, keep_ids=None, minimum_frame_mm=None):
    """Reflow part geometry, preserving its requested order within each sheet group.

    Part geometry, dimensions and view names move by translation alone. Each
    frame fits its own drawing and uses the landscape title-block proportions.
    minimum_frame_mm remains readable for existing jobs from the uniform-frame release.
    """
    sheets = list(sheets)
    by_id = {s["id"]:s for s in sheets}
    keys = list(by_id) if keep_ids is None else list(keep_ids)
    if len(sheets)!=len(by_id) or not keys or len(keys)!=len(set(keys)) or set(keys)-by_id.keys():
        raise ValueError("排版需要有序、唯一的有效图幅 ID。")
    if minimum_frame_mm is not None:
        if (not isinstance(minimum_frame_mm,(list,tuple)) or len(minimum_frame_mm)!=2 or
                any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in minimum_frame_mm)):
            raise ValueError("minimum_frame_mm 须为两个以毫米为单位的正数。")
    groups = _groups(doc, sheets)
    pages = []
    for key in keys:
        s = by_id[key]
        entities = groups[key]
        for entity in list(entities):
            if (entity.dxftype()=="TEXT" and entity.dxf.layer=="INFO" and
                    entity.plain_text().strip().upper() in VIEW_NAMES):
                groups[key].remove(entity)
                doc.modelspace().delete_entity(entity)
        notes = [e for e in entities if e.dxf.layer=="INFO" and e.dxftype()=="MTEXT"]
        if len(notes)!=1:
            raise ValueError(f"{key} 图形旁需有一个可编辑的制造说明文本。")
        note = notes[0]
        category = part_category(s) if "part_category" in s else category_from_note(note.plain_text())
        pages.append((category,s,note))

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
    pages.sort(key=lambda page: ("carton","pallet","epe").index(page[0]))
    upper_count = sum(page[0]!="epe" for page in pages)
    row_gap = math.inf
    x,previous_height = 0.,0.
    measures = [_measure_sheet(s,groups[s["id"]],category,note) for category,s,note in pages]
    scales = _balanced_scales(measures)
    for number,((category,s,note),m,(scale,annotation)) in enumerate(zip(pages,measures,scales),1):
        key = s["id"]
        entities = groups[key]
        x0,y0,x1,y1 = s["frame_mm"]
        bounds,figure,table=m["bounds"],m["figure"],m["table"]
        bom_scale=m["table_scale"]
        rect,note_anchor,bom_box=content_layout(*m["layout_args"],frame_factor=scale/annotation,
                                               table_size=m["table_size"],table_scale=bom_scale)
        row = 2 if upper_count and category=="epe" else 1
        column = number-upper_count if row==2 else number
        width,height = PAPER_W*scale,PAPER_H*scale
        if column==1:
            x = 0.
        else:
            x += max(min(height,previous_height)*.06,10.)
        if row==1:
            row_gap = min(row_gap,max(10.,.06*height))
        y = -height-row_gap if row==2 else 0.
        x0,y0 = s["frame_mm"][:2]
        matrix = _paper_transform(x0,y0,x,y,m["old_scale"],scale)
        title = s["title_mm"]
        old_annotation=(title[2]-title[0])/140.
        title_matrix=_paper_transform(title[2],title[1],x+287.*scale,y+10.*scale,old_annotation,annotation)
        for entity in m["frame"]:
            if entity.dxftype()=="MTEXT" and entity.dxf.layer=="TITLE_VALUES":
                p = entity.dxf.insert
                u,v = 287.+(p.x-title[2])/old_annotation,10.+(p.y-title[1])/old_annotation
                if abs(u-278.3)<1e-4:
                    if abs(v-19)<1e-4:
                        entity.text = str(len(pages))
                    elif abs(v-13)<1e-4:
                        entity.text = str(number)
            entity.transform(matrix if is_frame_border(entity,title) else title_matrix)
        dx = x+(rect[0]+rect[2])*.5*annotation - bounds.center.x
        dy = y+(rect[1]+rect[3])*.5*annotation - bounds.center.y
        shift = Matrix44.translate(dx,dy,0.)
        for entity in figure:
            entity.transform(shift)
        note_bounds=m["note_bounds"]
        note.transform(Matrix44.chain(Matrix44.translate(-note_bounds.extmin.x,-note_bounds.extmax.y,0.),
                                      Matrix44.scale(m["note_fit"]*annotation/m["note_scale"]),
                                      Matrix44.translate(x+note_anchor[0]*annotation,y+note_anchor[1]*annotation,0.)))
        for entity in entities:
            if entity.dxf.layer=="PALLET_BOM":
                doc.modelspace().delete_entity(entity)
        bom_report = {}
        if table is not None:
            from pallet_bom import draw_bom
            left,bottom,right,top = bom_box
            area = [x+left*annotation,y+bottom*annotation,x+right*annotation,y+top*annotation]
            draw_bom(doc.modelspace(),table,area[:2],annotation*bom_scale,bordered_by_frame=True)
            bom_report = {"pallet_bom":table, "bom_bounds_mm":area}
        p,q = title_matrix.transform((title[0],title[1],0)),title_matrix.transform((title[2],title[3],0))
        tx,ty = s["translation_mm"]
        result.append({**s, **bom_report, "part_category":category, "row":row, "column":column,
                       "frame_mm":[x,y,x+width,y+height], "title_mm":[p.x,p.y,q.x,q.y],
                       "translation_mm":[tx+dx,ty+dy],
                       "figure_bounds_mm":[bounds.extmin.x+dx,bounds.extmin.y+dy,
                                           bounds.extmax.x+dx,bounds.extmax.y+dy],
                       "note_block":{**s["note_block"],"handle":note.dxf.handle},
                       "dimension_paper_height_mm":s["dimension_text_height_mm"]/scale})
        x += width
        previous_height = height
    previous_layouts = {s["paper_layout"]["name"] for s in sheets if s.get("paper_layout")}
    add_sheet_layouts(doc,result,previous_layouts=previous_layouts)
    zoom.extents(doc.modelspace(),factor=1.03)
    return result
