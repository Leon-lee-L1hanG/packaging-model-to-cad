"""Make one millimetre A4 plot layout for each model-space sheet."""
from ezdxf import bbox
from ezdxf.lldxf.const import VSF_TURN_VIEWPORT_OFF, VSF_VIEWPORT_ZOOM_LOCKING
from ezdxf.math import Matrix44


FRAME_LAYERS = {"FRAME", "TITLE_VALUES", "TITLE_LOGO"}
VIEWPORT_LAYER = "SHEET_VIEWPORT"


def _mapped_copy(layout, entity, matrix):
    copy = entity.copy()
    copy.transform(matrix)
    layout.add_entity(copy)
    return copy


def _fit(rect, width, height):
    x0, y0, x1, y1 = rect
    return min((x1-x0-2)/max(width,1.e-6), (y1-y0-2)/max(height,1.e-6))


def column_scales(nw, nh, table_size):
    """Fit the editable note and table together between the title and top margin."""
    note_scale = min(1., 129./max(nw, 1.), 152./max(nh, 1.))
    if table_size is None:
        return note_scale, 1.
    w, h = table_size
    table_scale = min(1., 140./w)
    available = 196. - 40. - 5.
    combined = nh*note_scale + h*table_scale
    shrink = min(1., available/combined)
    return note_scale*shrink, table_scale*shrink


def content_layout(width, height, nw, nh, *, frame_factor=1., table_size=None, table_scale=1.):
    """Paper-mm rectangles for one part, its note, and the pallet table above the title."""
    table_box = None
    # One annotation unit is a paper millimetre on a print layout. In model
    # space the title and parts list can keep a shared size inside a bigger frame.
    left = 10.*frame_factor + 4.
    right = 287.*frame_factor - 4.
    top = 200.*frame_factor - 4.
    title_top = 10.*frame_factor + 30.
    note_left = right-nw
    body_right = note_left-6.
    note_bottom = title_top+4.
    candidates = [(body_right,note_bottom)]
    if table_size is not None:
        w,h = table_size
        table_right = 287.*frame_factor
        table_left,table_top = table_right-w*table_scale, title_top+h*table_scale
        table_box = (table_left,title_top,table_right,table_top)
        candidates = [(min(body_right,table_left-5.),note_bottom), (body_right,table_top+5.)]
        note_bottom = table_top+5.
    # Share a vertical centre even when a wide, shallow blank occupies only a
    # fraction of the figure area. On a pallet sheet the note sits above its BOM.
    rectangles = []
    for end, bottom in candidates:
        cy = min(top-nh/2, max(note_bottom+nh/2, (bottom+top)/2))
        half_height = min(cy-bottom, top-cy)
        rectangles.append((left,cy-half_height,end,cy+half_height))
    rect = max(rectangles,key=lambda r:_fit(r,width,height))
    return rect,(note_left,(rect[1]+rect[3]+nh)/2),table_box


def is_frame_border(entity, title):
    """The eight inner/outer border lines extend past the title rectangle."""
    if entity.dxftype()!="LINE" or entity.dxf.layer!="FRAME":
        return False
    l,b,r,t = title
    return any(not(l-1e-5<=p.x<=r+1e-5 and b-1e-5<=p.y<=t+1e-5)
               for p in (entity.dxf.start,entity.dxf.end))


def add_sheet_layouts(doc, sheets, *, previous_layouts=()):
    """Add paper-only frames/notes and locked viewports onto the original geometry."""
    model = doc.modelspace()
    if VIEWPORT_LAYER not in doc.layers:
        doc.layers.new(VIEWPORT_LAYER, dxfattribs={"plot":0})
    frames = [e for e in model if e.dxf.layer in FRAME_LAYERS]
    labels = list(model.query('TEXT[layer=="INFO"]'))
    cache = bbox.Cache()
    generated = set()
    for name in previous_layouts:
        if name in doc.layouts and name.startswith("图纸") and name[2:].isdigit():
            layout = doc.layouts.get(name)
            if len(layout.query('VIEWPORT[layer=="SHEET_VIEWPORT"]')) == 1:
                generated.add(name)
    for index, sheet in enumerate(sheets, 1):
        name = f"图纸{index:02d}"
        if name in generated:
            paper = doc.layouts.get(name)
            paper.delete_all_entities()
            generated.remove(name)
        elif index==1 and "Layout1" in doc.layouts and all(
                e.dxftype()=="VIEWPORT" for e in doc.layouts.get("Layout1")):
            doc.layouts.rename("Layout1",name)
            paper = doc.layouts.get(name)
        else:
            paper = doc.layouts.new(name)
        paper.page_setup(size=(297,210), scale=(1,1), name="ISO_full_bleed_A4")
        x0, y0, x1, y1 = sheet["frame_mm"]
        frame_matrix = Matrix44.chain(Matrix44.translate(-x0,-y0,0), Matrix44.scale(297/(x1-x0)))
        title = sheet["title_mm"]
        title_scale = (title[2]-title[0])/140.
        title_matrix = Matrix44.chain(Matrix44.translate(-title[2],-title[1],0),
                                      Matrix44.scale(1./title_scale),Matrix44.translate(287,10,0))
        for entity in frames:
            middle = bbox.extents([entity], cache=cache).center
            if x0-1.e-5<=middle.x<=x1+1.e-5 and y0-1.e-5<=middle.y<=y1+1.e-5:
                _mapped_copy(paper,entity,frame_matrix if is_frame_border(entity,title) else title_matrix)

        # Use the same text, explicit wrapping and style as the editable model note.
        source_note = doc.entitydb[sheet["note_block"]["handle"]]
        note = source_note.copy()
        note.dxf.insert = (0,0)
        note.dxf.width = sheet["note_block"]["paper_width_mm"]
        note.dxf.char_height = sheet["note_block"]["paper_height_mm"]
        paper.add_entity(note)
        text_box = bbox.extents([note])
        table = sheet.get("pallet_bom")
        from pallet_bom import bom_size, draw_bom
        table_size = bom_size(table) if table is not None else None
        fit,table_scale = column_scales(text_box.size.x, text_box.size.y, table_size)
        if fit<1:
            note.transform(Matrix44.scale(fit))
            text_box = bbox.extents([note])
        nw, nh = text_box.size.x, text_box.size.y
        left,bottom,right,top = sheet["figure_bounds_mm"]
        width,height = right-left,top-bottom
        rect,(nx,ny),table_box = content_layout(width,height,nw,nh,table_size=table_size,table_scale=table_scale)
        if table_box is not None:
            draw_bom(paper,table,table_box[:2],table_scale,bordered_by_frame=True)
        note.translate(nx-text_box.extmin.x, ny-text_box.extmax.y, 0)

        zoom = _fit(rect,width,height)
        dim_height = sheet["dimension_text_height_mm"]
        if dim_height>0:
            zoom = min(zoom, sheet.get("dimension_target_paper_mm",4.5)/dim_height)
        px,py = (rect[0]+rect[2])/2,(rect[1]+rect[3])/2
        cx,cy = (left+right)/2,(bottom+top)/2
        w,h = width*zoom+2,height*zoom+2
        view = paper.add_viewport(center=(px,py),size=(w,h),view_center_point=(cx,cy),
                                  view_height=h/zoom,dxfattribs={"layer":VIEWPORT_LAYER,
                                                                 "flags":VSF_VIEWPORT_ZOOM_LOCKING})
        # In model space INFO holds both off-figure notes and the small view names.
        # Keep labels in their plotted positions without showing the model note twice.
        for layer in (*sorted(FRAME_LAYERS),"INFO","PALLET_BOM"):
            if layer in doc.layers:
                view.freeze(layer)
        body_matrix = Matrix44.chain(Matrix44.translate(-cx,-cy,0), Matrix44.scale(zoom),
                                     Matrix44.translate(px,py,0))
        for label in labels:
            if x0<=label.dxf.insert.x<=x1 and y0<=label.dxf.insert.y<=y1:
                printed = _mapped_copy(paper,label,body_matrix)
                if (sheet.get("part_category") in ("pallet","epe")
                        and (printed.plain_text() in ("主视","俯视","右视","轴测总视图")
                             or printed.plain_text().startswith("剖视"))):
                    # The source label is centered above its view. Keep its
                    # drawing clearance even when another view limits the zoom.
                    old_height = printed.dxf.height
                    printed.dxf.height = 2.5
                    printed.translate(0, max(0., .9*(2.5-old_height)), 0)
        sheet["paper_layout"] = {"name":name, "size_mm":[297.,210.], "viewport":view.dxf.handle,
                                 "paper_per_model_mm":zoom, "dimension_text_height_mm":dim_height*zoom,
                                 "note_text_height_mm":note.dxf.char_height}
    for name in generated:
        doc.layouts.delete(name)


def paper_layout_signature(doc):
    """Compare the printable geometry and controlling viewport settings after DWG round-trip."""
    def vec(point):
        return tuple(round(float(x),5) for x in point)
    result=[]
    for name in doc.layouts.names_in_taborder():
        if not (name.startswith("图纸") and name[2:].isdigit()):
            continue
        paper=doc.layouts.get(name)
        settings=paper.dxf_layout.dxf
        entities=[]
        for e in paper:
            d=e.dxf
            kind=e.dxftype()
            if kind=="VIEWPORT":
                if d.layer.upper()=="VIEWPORTS":  # the paper-space screen view
                    continue
                # Inactive tabs can round-trip with group 68/69 both zero. The
                # persistent off flag, lock flag and plot layer define this view.
                if (d.layer!=VIEWPORT_LAYER or d.flags & VSF_TURN_VIEWPORT_OFF
                        or not (d.flags & VSF_VIEWPORT_ZOOM_LOCKING) or doc.layers.get(d.layer).dxf.plot):
                    raise ValueError(f"{name} 的视口须开启并锁定，边线图层须不打印。")
                details=(vec(d.center),vec(d.view_center_point)[:2],vec((d.width,d.height,d.view_height)),
                         vec(d.view_direction_vector),vec(d.view_target_point),round(d.view_twist_angle,5),
                         tuple(sorted(s.upper() for s in e.frozen_layers)))
            elif kind=="LINE" and d.layer in ("FRAME","PALLET_BOM"):
                details=vec(d.start),vec(d.end)
            elif kind=="INSERT" and d.layer=="TITLE_LOGO":
                details=d.name,vec(d.insert),vec((d.xscale,d.yscale,d.rotation))
            elif kind=="TEXT":
                alignment,p,q=e.get_placement()
                details=e.plain_text(),alignment.name,vec(p),vec(q) if q is not None else (),round(d.height,5)
            elif kind=="MTEXT":
                details=e.plain_text(),vec(d.insert),vec((d.char_height,d.width or 0.)),d.attachment_point
            else:
                raise ValueError(f"{name} 出现意外纸空间图元 {kind} / {d.layer}。")
            entities.append((kind,d.layer,d.get("color",256),details))
        if sum(item[0]=="VIEWPORT" for item in entities)!=1:
            raise ValueError(f"{name} 应保留一个展示分件的锁定视口。")
        result.append((name,vec((settings.paper_width,settings.paper_height,settings.scale_numerator,
                                  settings.scale_denominator)),settings.plot_rotation,
                       settings.plot_paper_units,tuple(sorted(entities))))
    return tuple(result)
