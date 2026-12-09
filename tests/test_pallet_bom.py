import sys
import unittest
from pathlib import Path

import cadquery as cq
import ezdxf
from ezdxf import bbox

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from model_geometry import discrepancy
from pallet_bom import bom_size, draw_bom, make_pallet_bom, rectangular_size


def board(dx=0):
    return cq.Workplane("XY").box(160,32,12).val().translate((dx,0,0))


class PalletBom(unittest.TestCase):
    def test_recover_only_unambiguous_live_parts(self):
        solids={i:board(200*i) for i in range(1,5)}
        def detail(i,name,**kw):
            return dict({"role":"packaging","name":name,"solid_indices":[i],"material":"合板"},**kw)
        children=[detail(1,"已知底板"),detail(2,"旧版本",role="reference"),
                  detail(2,"方案总装",assembly_reference=True),detail(3,"冲突A"),detail(3,"冲突B"),
                  detail(4,"外部件",solid_indices=[4,50])]
        rows=make_pallet_bom({},solids,discrepancy,children)["rows"]
        self.assertEqual([r["name"] for r in rows],["已知底板","规格组"])
        self.assertEqual(rows[0]["material"],"合板")
        self.assertEqual(rows[1]["solid_indices"],[2,3,4])

    def test_indexed_and_documented_rows(self):
        solids={2:board(),4:board(220).rotate((0,0,0),(0,0,1),34)}
        row={"name":"面板","solid_indices":[2,4],"size_mm":[160,32,12]}
        def build(**changes):
            return make_pallet_bom({"quantity":3,"pallet_bom":{"basis":"原创来源",
                            "rows":[{**row,**changes}]}},solids,discrepancy)
        checked=build()["rows"][0]
        self.assertEqual(checked["quantity"],2)
        self.assertEqual((checked["material"],checked["code"]),("",""))
        for changes in ({"size_mm":[160,30,12]}, {"quantity":6}, {"solid_indices":[2,2]},
                        {"solid_indices":[44]}, {"solid_indices":[2]}):
            with self.assertRaises(ValueError):
                build(**changes)
        from_document=make_pallet_bom({"pallet_bom":{"basis":"单体模型配套明细",
                         "rows":[{"name":"脚墩","quantity":4,"size_mm":[70,60,50]}]}},
                         {8:board()},discrepancy)
        self.assertEqual(from_document["rows"][0]["quantity"],4)
        self.assertIsNone(make_pallet_bom({}, {8:board()},discrepancy)["rows"][0]["quantity"])

    def test_a_pocket_is_not_a_board_blank(self):
        one=cq.Workplane("XY").box(160,32,12)
        two=one.faces(">Z").workplane().hole(4,4).val()
        self.assertIsNone(rectangular_size(two))
        self.assertEqual(rectangular_size(board()),[160,32,12])
        with self.assertRaisesRegex(ValueError,"加工特征"):
            make_pallet_bom({"pallet_bom":{"basis":"试算",
                "rows":[{"name":"同件","solid_indices":[1,2]}]}},{1:one.val(),2:two},discrepancy)
        candidates=make_pallet_bom({}, {1:board(),2:board(220),3:two},discrepancy)
        self.assertEqual([r["solid_indices"] for r in candidates["rows"]],[[1,2],[3]])
        self.assertIn("待核",candidates["rows"][0]["remark"])
        self.assertIsNone(candidates["rows"][1]["size_mm"])

    def test_editable_six_columns_from_bottom(self):
        doc=ezdxf.new()
        doc.styles.new("SHEET_DIM_TEXT",dxfattribs={"font":"simsun.ttc","width":.667})
        table=make_pallet_bom({"pallet_bom":{"basis":"节点",
            "rows":[{"name":"面板","solid_indices":[1]},{"name":"底板","solid_indices":[2]}]}},
            {1:board(),2:board(220)},discrepancy)
        self.assertEqual(bom_size(table),(140,28))
        ms=doc.modelspace()
        draw_bom(ms,table,(10,100),1.)
        for e in ms:
            self.assertEqual(e.dxf.layer,"PALLET_BOM")
        horizontal=[e for e in ms.query("LINE") if e.dxf.start.y==e.dxf.end.y]
        self.assertEqual(len(horizontal),4)
        self.assertTrue(all(e.dxf.end.x-e.dxf.start.x==140. for e in horizontal))
        labels={e.plain_text():e for e in ms.query("TEXT")}
        self.assertEqual(sum(e.plain_text()=="160*32*12" for e in ms.query("TEXT")),2)
        for name in ("序号","代号","名称","数量","材料","备注"):
            self.assertEqual(labels[name].dxf.align_point.y,107)
            self.assertEqual(labels[name].dxf.height,5)
        self.assertGreater(labels["底板"].dxf.align_point.y,labels["面板"].dxf.align_point.y)
        widths=(8,30,30,12,30,30)
        x=10
        for header,width in zip(("序号","代号","名称","数量","材料","备注"),widths):
            b=bbox.extents([labels[header]])
            self.assertGreater(b.extmin.x,x)
            self.assertLess(b.extmax.x,x+width)
            x+=width
