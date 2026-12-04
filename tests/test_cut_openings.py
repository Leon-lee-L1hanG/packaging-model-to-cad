from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import json
import sys

import cadquery as cq
import ezdxf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT / "scripts"))
from draw import build
from draft_sheets import draft_sheets, draft_sheets_with_readback
from model_geometry import prepare_geometry_with_readback
from step_inventory import digest


class CutOpeningTest(TestCase):
    def test_original_model_controls_each_cutout_and_diameter(self):
        rectangle = cq.Workplane("XY").rect(200,100).extrude(7).val()
        slotted = cq.Workplane("XY").rect(200,100).slot2D(44,12).extrude(7).val()
        disc = cq.Workplane("XY").circle(35).extrude(7).val()
        drilled = cq.Workplane("XY").rect(200,100).circle(6).extrude(7).val()
        with TemporaryDirectory() as temp:
            work = Path(temp)
            step = work / "panels.step"
            cq.exporters.export(cq.Compound.makeCompound([shape.translate((i*300,0,0))
                for i,shape in enumerate((rectangle,slotted,disc,drilled))]),str(step))
            rows = [dict(id=str(i),role="packaging",method="profile",name=name,solid_indices=[i],
                         selection_basis="本测试工单指定的四块包装片，以各片实际截面下料。",
                         profile_normal=[0,0,1],profile_x_axis=[1,0,0]) for i,name in
                    enumerate(["实心板","带孔侧板","圆垫片","定位板"],1)]
            job = dict(step_sha256=digest(step),parts=rows)
            jobfile = work / "job.json"
            jobfile.write_text(json.dumps(job),encoding="utf8")
            result = build(Namespace(step=step,job=jobfile,output=work/"issued.dxf",
                                     machine_paths=work/"paths",acad=None,oda=None))
            report = json.loads(Path(result["report"]).read_bytes())
            sheets = report["drawing"]["sheets"]
            self.assertEqual([len(s["cut_openings"]) for s in sheets],[0,1,0,1])
            self.assertEqual([s["holes"] for s in report["geometry"]["parts"]],[0,1,0,1])
            manifests = json.loads((work/"paths/manifest.json").read_bytes())["parts"]
            self.assertEqual([s["holes"] for s in manifests],[0,1,0,1])
            bounds = sheets[1]["cut_openings"][0]["bounds_mm"]
            for actual, expected in zip(bounds,[78,44,122,56]):
                self.assertAlmostEqual(actual,expected,places=5)
            self.assertIn("opening_width",sheets[1]["dimension_sources"])
            self.assertIn("outline_diameter",sheets[2]["dimension_sources"])
            self.assertFalse(any(f.startswith("hole_") for f in sheets[2]["dimension_sources"]))
            self.assertIn("hole_diameter",sheets[3]["dimension_sources"])
            for item in manifests:
                doc = ezdxf.readfile(work/"paths"/item["file"])
                self.assertTrue(all(e.dxf.layer=="CUT" for e in doc.modelspace()))

            # A separately edited intermediate DXF must not acquire a fake opening on the sheet.
            geometry, model = prepare_geometry_with_readback(step,job,work/"intermediate.dxf")
            with self.assertRaisesRegex(ValueError,"STEP 哈希"):
                draft_sheets_with_readback(model,geometry,{**job,"step_sha256":"0"*64},work/"unrelated.dxf")
            swapped = {**job,"parts":[{**rows[0],"solid_indices":[2]},*rows[1:]]}
            with self.assertRaisesRegex(ValueError,"实体编号"):
                draft_sheets_with_readback(model,geometry,swapped,work/"swapped.dxf")
            claimed = {"type":"x","p1":[78,50],"p2":[122,50],"placement":"inside"}
            invented = {**job,"parts":[{**rows[0],"dimensions":[claimed]},*rows[1:]]}
            with self.assertRaisesRegex(ValueError,"取点"):
                draft_sheets_with_readback(model,geometry,invented,work/"invented.dxf")
            model.modelspace().add_circle((100,50),6,dxfattribs={"layer":geometry["parts"][0]["layers"]["CUT"]})
            model.saveas(work/"tampered.dxf")
            with self.assertRaisesRegex(ValueError,"SHA-256"):
                draft_sheets(work/"tampered.dxf",geometry,job,work/"altered.dxf")
            with self.assertRaisesRegex(ValueError,"闭合内切口"):
                draft_sheets_with_readback(model,geometry,job,work/"modified.dxf")
            self.assertFalse((work/"modified.dxf").exists())

    def test_hand_hole_in_a_formed_wall_does_not_generate_a_template_cut(self):
        shell = cq.Workplane("XY").rect(160,100).rect(146,86).extrude(130).val()
        tool = (cq.Workplane("XZ").center(0,75).slot2D(44,12).extrude(12)
                .val().translate((0,54,0)))
        with TemporaryDirectory() as temp:
            work = Path(temp)
            source = work/"formed.step"
            shaped = shell.cut(tool)
            self.assertLess(shaped.Volume(),shell.Volume())
            cq.exporters.export(shaped,str(source))
            spec = dict(id="S",role="packaging",method="sleeve",name="围框",solid_indices=[1],
                        material="瓦楞纸板",process={"seam_mm":30})
            job = dict(step_sha256=digest(source),parts=[spec])
            with self.assertRaisesRegex(ValueError,"完整几何不符"):
                prepare_geometry_with_readback(source,job,work/"unverified.dxf")
            self.assertFalse((work/"unverified.dxf").exists())
