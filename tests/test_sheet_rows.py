import sys
import unittest
from pathlib import Path

import ezdxf
from ezdxf import bbox

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from draft_sheets import draw_frame
from part_categories import part_category
from sheet_frames import reframe_sheets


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
    def test_two_rows_and_reflow(self):
        doc, legacy = old_drawing()
        saved = doc.layouts.new("手工校样")
        retained = saved.add_text("保留")
        pages = reframe_sheets(doc, legacy)
        self.assertEqual([(s["id"],s["row"],s["column"]) for s in pages],
                         [("cap",1,1),("pallet",1,2),("end",2,1),("corner",2,2)])
        for upper,lower in zip(pages[:2],pages[2:]):
            self.assertEqual(upper["frame_mm"][0::2],lower["frame_mm"][0::2])
            self.assertLess(lower["frame_mm"][3],upper["frame_mm"][1])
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

    def test_paper_view_names(self):
        doc, sheets = old_drawing()
        for e in doc.modelspace().query('TEXT[layer=="INFO"]'):
            e.dxf.text = "主视"
            e.dxf.height = .8
        for s in reframe_sheets(doc, sheets):
            layout = doc.layouts.get(s["paper_layout"]["name"])
            text, = layout.query('TEXT[layer=="INFO"]')
            height = 2.5 if s["part_category"]!="carton" else .8*s["paper_layout"]["paper_per_model_mm"]
            self.assertAlmostEqual(text.dxf.height, height)


if __name__ == "__main__":
    unittest.main()
