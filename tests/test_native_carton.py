import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import cadquery as cq
import ezdxf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from native_carton import check_dieline, check_tree_selection, named_carton_body, rigid_match


class NativeCartonTests(unittest.TestCase):
    def test_whole_carton_selection_is_bound_to_its_state_and_all_its_panels(self):
        branches={i:[["assembly","Fefco 0203 BC-flute","Closed"]] for i in range(3,7)}
        job={"name":"外箱（FEFCO 0203）", "solid_indices":[3], "method":"views"}
        with self.assertRaisesRegex(ValueError, "全部板件"):
            check_tree_selection(job,branches,{"closed"})
        self.assertIsNone(check_tree_selection({**job,"name":"前壁板"},branches,{"closed"}))
        whole={**job,"method":"native_carton","solid_indices":[3,4,5,6]}
        self.assertEqual(check_tree_selection(whole,branches,{"closed"}),"fefco 0203 bc-flute")
        with self.assertRaisesRegex(ValueError, "状态"):
            check_tree_selection(whole,branches,{"plano"},"fefco 0203 bc-flute")
        for method in ("cap","sleeve","profile"):
            with self.subTest(method=method), self.assertRaisesRegex(ValueError, "整套 FEFCO"):
                check_tree_selection({**whole,"method":method},branches,{"closed"})
        self.assertTrue(named_carton_body("半页箱（工艺版）"))
        self.assertFalse(named_carton_body("半页箱内衬"))

    def test_equal_volume_and_bounds_do_not_establish_rigid_equivalence(self):
        block=cq.Solid.makeBox(21,15,5)
        def drilled(x):
            return block.cut(cq.Solid.makeCylinder(2,5,cq.Vector(x,6,0)))
        source=drilled(5)
        transformed=source.rotate((0,0,0),(1,1,0),45).translate((3,-9,11))
        self.assertLess(rigid_match(source,transformed),1e-5)
        with self.assertRaisesRegex(ValueError, "实体不一致"):
            rigid_match(source,drilled(7))

    def test_machine_evidence_checks_each_actual_cut_and_crease(self):
        # One original, simple panel drawing. Its independently specified reference
        # is translated and runs the outer edges in the opposite direction.
        doc=ezdxf.new("R2013",units=4)
        layers={"CUT":"P1_CUT","FOLD":"P1_FOLD"}
        outline=[(0,0),(40,0),(40,30),(0,30)]
        for a,b in zip(outline,outline[1:]+outline[:1]):
            doc.modelspace().add_line(a,b,dxfattribs={"layer":layers["CUT"]})
        doc.modelspace().add_line((14,0),(14,30),dxfattribs={"layer":layers["FOLD"]})
        drawing=SimpleNamespace(msp=doc.modelspace())
        with TemporaryDirectory() as work:
            path=Path(work)/"reference.dxf"
            ref=ezdxf.new("R2013",units=4)
            for name,color in (("CUT",7),("FOLD",1)):
                ref.layers.new(name,dxfattribs={"color":color,"linetype":"CONTINUOUS"})
            loop=[(110,18),(110,48),(150,48),(150,18)]
            for a,b in zip(loop,loop[1:]+loop[:1]):
                ref.modelspace().add_line(a,b,dxfattribs={"layer":"CUT"})
            crease=ref.modelspace().add_line((124,48),(124,18),dxfattribs={"layer":"FOLD"})
            ref.saveas(path)
            check_dieline(path,drawing,layers)
            crease.translate(1,0,0)
            ref.saveas(path)
            with self.assertRaisesRegex(ValueError, "与本单原生平展不一致"):
                check_dieline(path,drawing,layers)


if __name__=="__main__":
    unittest.main()
