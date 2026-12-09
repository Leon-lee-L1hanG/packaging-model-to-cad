import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf
from ezdxf import bbox

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from draft_sheets import draft_sheets_with_readback, draw_frame, part_specification, sheet_notes
from part_categories import part_category
from sheet_frames import MAX_FRAME_RATIO, reframe_sheets


def old_drawing():
    """Build a small legacy drawing whose sheet records predate part_category."""
    doc = ezdxf.new()
    for name in ("FRAME", "INFO", "TITLE_VALUES", "DIM"):
        doc.layers.new(name)
    for name in ("SHEET_TEXT", "SHEET_DIM_TEXT"):
        doc.styles.new(name, dxfattribs={"font":"simsun.ttc"})
    model = doc.modelspace()
    sheets = []
    for i,(key,name,material) in enumerate([
        ("end", "左端衬", "EPE"), ("pallet", "运输栈板", "木材"),
        ("cap", "地盖", "瓦楞纸板"), ("corner", "珍珠棉护角", "珍珠棉")
    ]):
        x = 340.*i
        title = draw_frame(model,x,297.,210.,True,{"pagination":"auto"},i+1,4)
        layer = key+"_VIEW"
        doc.layers.new(layer)
        model.add_line((x+40,85),(x+120,135),dxfattribs={"layer":layer})
        label = model.add_text(key, dxfattribs={"layer":"INFO","height":3})
        label.set_placement((x+50,140))
        note = model.add_mtext(f"品名：{name}\\P材质：{material}",
                               dxfattribs={"layer":"INFO","insert":(x+188,165),
                                           "width":80,"char_height":4,"attachment_point":1})
        sheets.append({"id":key,"frame_mm":[x,0,x+297,210],"title_mm":title,
                       "translation_mm":[x,0],"dimension_text_height_mm":4.5,
                       "note_block":{"handle":note.dxf.handle,"paper_width_mm":80,"paper_height_mm":4}})
    return doc, sheets


class RowLayouts(unittest.TestCase):
    def test_formed_specification_uses_assembly_dimensions_even_for_one_blank(self):
        part={"id":"carton","blank_size_mm":[1024,560],"production_mm":[312,216,275],
              "formed_size_mm":[325,235,289],"production_status":"review"}
        for job,wanted in (({}, "325*235*289"),({"formed_size_mm":[310,220,275]}, "310*220*275")):
            size,basis=part_specification(part,job,"native_carton",None)
            self.assertTrue(basis)
            self.assertEqual(sheet_notes(part,job,"native_carton",size)[1],"规格："+wanted)
        del part["formed_size_mm"]
        size,_=part_specification(part,{},"native_carton",None)
        self.assertEqual(sheet_notes(part,{},"native_carton",size)[1],"规格：")
        with self.assertRaises(ValueError):
            part_specification(part,{"formed_size_mm":[1024,560]},"native_carton",None)

    def test_manufacturing_note_is_right_of_drawing_in_model_and_paper(self):
        doc, sheets = old_drawing()
        for sheet in sheets:
            start = sheet["frame_mm"][0]
            doc.modelspace().add_line((start+12,110), (start+280,110),
                                      dxfattribs={"layer":sheet["id"]+"_VIEW"})
            if sheet["id"] == "pallet":
                from pallet_bom import unresolved_bom
                table = unresolved_bom()
                table["rows"] = [dict(table["rows"][0],item=i) for i in range(1,26)]
                sheet["pallet_bom"] = table
        for sheet in reframe_sheets(doc,sheets):
            model_note = bbox.extents([doc.entitydb[sheet["note_block"]["handle"]]])
            frame = sheet["frame_mm"]
            figure = sheet["figure_bounds_mm"]
            self.assertGreater(model_note.extmin.x,figure[2])
            self.assertLess(model_note.extmax.x,frame[2])
            self.assertAlmostEqual(model_note.center.y,(figure[1]+figure[3])/2)
            self.assertGreater(model_note.extmin.y,sheet.get("bom_bounds_mm",sheet["title_mm"])[3])
            layout = doc.layouts.get(sheet["paper_layout"]["name"])
            note, = layout.query('MTEXT[layer=="INFO"]')
            box = bbox.extents([note])
            vp, = layout.query('VIEWPORT[layer=="SHEET_VIEWPORT"]')
            self.assertGreater(box.extmin.x,vp.dxf.center.x+vp.dxf.width/2)
            self.assertLess(box.extmax.x,287.)
            self.assertAlmostEqual(box.center.y,vp.dxf.center.y)
            self.assertGreater(box.extmin.y,40.)
            if sheet["id"]=="pallet":
                self.assertGreater(box.extmin.y,bbox.extents(layout.query('*[layer=="PALLET_BOM"]')).extmax.y)

    def test_native_numerals_fit_mixed_frames_and_actual_viewports(self):
        source = ezdxf.new()
        source.units = 4
        parts, specs = [], []
        for key, width, height in [("blank",1250.,1100.),("pad",405.,205.)]:
            cut,fold = key+"_CUT",key+"_FOLD"
            source.layers.new(cut)
            source.layers.new(fold)
            points=[(0,0),(width,0),(width,height),(0,height),(0,0)]
            for a,b in zip(points,points[1:]):
                source.modelspace().add_line(a,b,dxfattribs={"layer":cut})
            parts.append({"id":key,"method":"profile","layers":{"CUT":cut,"FOLD":fold}})
            spec={"id":key,"name":"蜂窝板","material":"蜂窝板","auto_feature_dimensions":False}
            if key=="blank":
                spec["dimensions"]=[]
                for x in [200,500,750]:
                    source.modelspace().add_line((x,0),(x,height),dxfattribs={"layer":fold})
                    spec["dimensions"].append({"type":"x","p1":[0,0],"p2":[x,0]})
            specs.append(spec)

        with TemporaryDirectory() as tmp:
            report,doc=draft_sheets_with_readback(source,{"parts":parts},{"parts":specs},Path(tmp)/"mixed.dxf")
        blank,pad=report["sheets"]
        self.assertEqual(report["native_dimensions"],7)
        self.assertGreater(pad["paper_layout"]["dimension_text_height_mm"],blank["paper_layout"]["dimension_text_height_mm"])
        self.assertGreater(pad["dimension_paper_height_mm"],3.5)
        for sheet in (blank,pad):
            self.assertFalse(sheet["dimension_text_collisions"] or sheet["dimension_line_collisions"])
            page = doc.layouts.get(sheet["paper_layout"]["name"])
            view, = page.query('VIEWPORT[layer=="SHEET_VIEWPORT"]')
            x0,y0,x1,y1 = sheet["frame_mm"]
            dimensions = [e for e in doc.modelspace().query("DIMENSION") if x0<e.dxf.defpoint.x<x1]
            self.assertEqual(len(dimensions),len(sheet["dimension_values_mm"]))
            for d in dimensions:
                text, = d.get_geometry_block().query("MTEXT")
                model_height = text.dxf.char_height
                self.assertAlmostEqual(model_height,d.override().get("dimtxt"))
                self.assertAlmostEqual(model_height*210/(y1-y0),sheet["dimension_paper_height_mm"])
                self.assertAlmostEqual(model_height*view.dxf.height/view.dxf.view_height,sheet["paper_layout"]["dimension_text_height_mm"])

    def test_two_rows_and_reflow(self):
        doc, legacy = old_drawing()
        saved = doc.layouts.new("手工校样")
        retained = saved.add_text("保留")
        pages = reframe_sheets(doc, legacy)
        self.assertEqual([(s["id"],s["row"],s["column"]) for s in pages],
                         [("cap",1,1),("pallet",1,2),("end",2,1),("corner",2,2)])
        self.assertEqual(pages[0]["frame_mm"][0], pages[2]["frame_mm"][0])
        self.assertLess(max(s["frame_mm"][3] for s in pages[2:]),min(s["frame_mm"][1] for s in pages[:2]))
        for i,s in enumerate(pages,1):
            layout = doc.layouts.get(s["paper_layout"]["name"])
            self.assertEqual([e.plain_text() for e in layout.query('TEXT[layer=="INFO"]')],[s["id"]])
            self.assertEqual(sorted(e.plain_text() for e in layout.query('MTEXT[layer=="TITLE_VALUES"]')),
                             sorted([str(i),str(len(pages))]))
            target = doc.modelspace().query(f'LINE[layer=="{s["id"]}_VIEW"]')[0]
            tx,ty = s["translation_mm"]
            self.assertAlmostEqual(target.dxf.start.x-tx,40.)
            self.assertAlmostEqual(target.dxf.start.y-ty,85.)
            paper_view, = layout.query('VIEWPORT[layer=="SHEET_VIEWPORT"]')
            center = paper_view.dxf.view_center_point
            x0,y0,x1,y1 = s["frame_mm"]
            self.assertTrue(x0<center.x<x1 and y0<center.y<y1)
            self.assertTrue(y0<bbox.extents([doc.entitydb[s["note_block"]["handle"]]]).extmin.y<y1)

        # Re-open the two-row result with a single category. Spare native
        # tabs go away, unrelated paper content survives, and numbering restarts.
        only_foam = reframe_sheets(doc,pages,keep_ids=["corner","end"])
        self.assertEqual([(s["row"],s["column"]) for s in only_foam],[(1,1),(1,2)])
        self.assertEqual(only_foam[0]["frame_mm"][:2],[0,0])
        self.assertNotIn("图纸03",doc.layouts)
        self.assertEqual(list(saved.query("TEXT")),[retained])
        self.assertEqual(len(doc.audit().errors),0)

    def test_categories_follow_item_evidence(self):
        self.assertEqual(part_category({"name":"栈板围框","material":"木制"}),"carton")
        self.assertEqual(part_category({"name":"U形护边","material":"待核"}),"carton")
        self.assertEqual(part_category({"name":"顶部衬垫","material":"EVA泡棉"}),"carton")
        self.assertEqual(part_category({"name":"顶部衬垫","material":"EVA（非EPE）"}),"carton")
        self.assertEqual(part_category({"name":"托盘","material":"木制"}),"pallet")
        self.assertEqual(part_category({"name":"EPE325短条"}),"epe")
        self.assertEqual(part_category({"name":"零件7","part_category":"pallet"}),"pallet")

    def test_frames_fit_each_part_from_legacy_uniform_layout(self):
        doc, old = old_drawing()
        model = doc.modelspace()
        corner, = model.query('LINE[layer=="corner_VIEW"]')
        x = old[-1]["frame_mm"][0]
        corner.dxf.start = (x+25,15,0)
        corner.dxf.end = (x+260,198,0)
        original = {s["id"]: model.query(f'LINE[layer=="{s["id"]}_VIEW"]')[0].dxf.start.x -
                    s["translation_mm"][0] for s in old}
        sheets = reframe_sheets(doc,old,minimum_frame_mm=[3564,2520])
        areas = {s["id"]:(s["frame_mm"][2]-s["frame_mm"][0]) for s in sheets}
        self.assertGreater(areas["corner"],areas["end"])
        self.assertLess(max(areas.values()),3564)
        for left,right in [(sheets[0],sheets[1]),(sheets[2],sheets[3])]:
            self.assertLess(left["frame_mm"][2],right["frame_mm"][0])
        again = reframe_sheets(doc,sheets)
        for old_page,page in zip(sheets,again,strict=True):
            for a,b in zip(old_page["frame_mm"],page["frame_mm"],strict=True):
                self.assertAlmostEqual(a,b,places=4)
            part, = model.query(f'LINE[layer=="{page["id"]}_VIEW"]')
            self.assertAlmostEqual(part.dxf.start.x-page["translation_mm"][0],original[page["id"]])
            paper = doc.layouts.get(page["paper_layout"]["name"])
            self.assertEqual((paper.dxf.paper_width,paper.dxf.paper_height),(297,210))
            if page["part_category"]=="pallet":
                self.assertAlmostEqual(page["title_mm"][2],page["bom_bounds_mm"][2])
                self.assertAlmostEqual(page["title_mm"][3],page["bom_bounds_mm"][1])
                view,=paper.query('VIEWPORT[layer=="SHEET_VIEWPORT"]')
                self.assertIn("PALLET_BOM",view.frozen_layers)
                self.assertEqual(len(paper.query('*[layer=="PALLET_BOM"]')),len(model.query('*[layer=="PALLET_BOM"]')))
                self.assertGreater(len(paper.query('*[layer=="PALLET_BOM"]')),0)

    def test_reframe_removes_plain_view_names_from_model_and_paper(self):
        doc, sheets = old_drawing()
        for e in doc.modelspace().query('TEXT[layer=="INFO"]'):
            e.dxf.text = "主视"
            e.dxf.height = .8
        for s in reframe_sheets(doc, sheets):
            layout = doc.layouts.get(s["paper_layout"]["name"])
            self.assertFalse(layout.query('TEXT[layer=="INFO"]'))
        self.assertFalse(doc.modelspace().query('TEXT[layer=="INFO"]'))

    def test_keep_mixed_frames_coordinated_without_scaling_model_geometry(self):
        doc,initial = old_drawing()
        # Model a large view sheet originally drafted at 10:1 model/paper
        # annotation scale. Move the other sheets clear of the larger border.
        from ezdxf.math import Matrix44
        model = doc.modelspace()
        for i in reversed(range(len(initial))):
            s = initial[i]
            old_x = s["frame_mm"][0]
            factor = 10. if s["id"]=="pallet" else 1.
            x = i*4000.
            transform = Matrix44.chain(Matrix44.translate(-old_x,0,0),Matrix44.scale(factor),
                                       Matrix44.translate(x,0,0))
            for e in model:
                if old_x-1e-6<=bbox.extents([e]).center.x<=old_x+297.+1e-6:
                    e.transform(transform)
            s["frame_mm"] = [x,0,x+297.*factor,210.*factor]
            l,b,r,t = s["title_mm"]
            s["title_mm"] = [x+(l-old_x)*factor,b*factor,x+(r-old_x)*factor,t*factor]
            s["dimension_text_height_mm"]*=factor
            s["translation_mm"]=[x,0]
        sheets = reframe_sheets(doc,initial)
        widths=[s["frame_mm"][2]-s["frame_mm"][0] for s in sheets]
        self.assertGreater(max(widths),min(widths))
        self.assertLessEqual(max(widths)/min(widths),MAX_FRAME_RATIO+1e-6)
        self.assertEqual(len({round(s["title_mm"][2]-s["title_mm"][0],4) for s in sheets}),1)
        for number,s in enumerate(sheets,1):
            scale=10. if s["id"]=="pallet" else 1.
            line,=model.query(f'LINE[layer=="{s["id"]}_VIEW"]')
            self.assertAlmostEqual(line.dxf.end.x-line.dxf.start.x,80*scale)
            page=doc.layouts.get(s["paper_layout"]["name"])
            self.assertEqual(sorted(e.plain_text() for e in page.query('MTEXT[layer=="TITLE_VALUES"]')),
                             sorted([str(number),"4"]))
            for e in page.query('MTEXT[layer=="TITLE_VALUES"]'):
                self.assertAlmostEqual(e.dxf.insert.x,278.3)
            if s["id"]=="pallet":
                self.assertAlmostEqual(s["title_mm"][3],s["bom_bounds_mm"][1])
                self.assertAlmostEqual(s["title_mm"][2],s["bom_bounds_mm"][2])
                for space in (model,page):
                    table=bbox.extents(space.query('*[layer=="PALLET_BOM"]'))
                    left,bottom=table.extmin.x,table.extmin.y
                    right,top=table.extmax.x,table.extmax.y
                    shared_edges=[[],[]]
                    for e in space.query('LINE[layer=="PALLET_BOM" | layer=="FRAME"]'):
                        a,b=e.dxf.start,e.dxf.end
                        if abs(a.x-right)<1e-5 and abs(b.x-right)<1e-5 and min(a.y,b.y)<=bottom+1e-5 and max(a.y,b.y)>=top-1e-5:
                            shared_edges[0].append(e.dxf.layer)
                        if abs(a.y-bottom)<1e-5 and abs(b.y-bottom)<1e-5 and min(a.x,b.x)<=left+1e-5 and max(a.x,b.x)>=right-1e-5:
                            shared_edges[1].append(e.dxf.layer)
                    self.assertEqual(shared_edges,[["FRAME"],["FRAME"]])
        repeated=reframe_sheets(doc,sheets)
        for a,b in zip(sheets,repeated):
            for key in ("frame_mm","title_mm","translation_mm"):
                for first,second in zip(a[key],b[key]):
                    self.assertAlmostEqual(first,second,places=4)


if __name__ == "__main__":
    unittest.main()
