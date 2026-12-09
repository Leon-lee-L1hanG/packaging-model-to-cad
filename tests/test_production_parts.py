import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cadquery as cq
from cadquery.occ_impl.exporters.assembly import exportAssembly
import ezdxf

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from draw import build
from production_parts import material_code, shell_plan
from step_inventory import digest
from test_production_sizes import invented_profile


class ProductionPartTest(unittest.TestCase):
    def test_trial_process_holds_only_its_sheet_including_legacy_trial_jobs(self):
        fixtures=Path(__file__).resolve().parents[1]/"examples"
        template=json.loads((fixtures/"job.json").read_bytes())
        for legacy in (False,True):
            with self.subTest(legacy=legacy), TemporaryDirectory() as tmp, patch.dict(os.environ,PACKAGING_CAD_CONFIG_DIR=tmp):
                root=Path(tmp)
                (root/"production-profile.json").write_text(json.dumps({"default_slot_mm":8.25}),encoding="utf8")
                board,_,cap=template["parts"][:3]
                params=dict(cap["process"])
                params.pop("slot_mm")
                lid={**cap,"process":params}
                if legacy:
                    lid["trial_process"]="四槽试样"
                else:
                    params["trial_only"]=True
                job=root/"job.json"
                job.write_text(json.dumps({**template,"parts":[board,lid]}),encoding="utf8")
                out=root/"trial.dxf"
                result=build(SimpleNamespace(step=fixtures/"fixture.step",job=job,output=out,acad=None,oda=None,machine_paths=root/"paths"))
                item,=result["production_parts"]
                self.assertTrue(item["trial_only"])
                self.assertEqual((item["production_status"],item["slot_source"],item["slot_mm"]),("review","local_default",8.25))
                report=json.loads(Path(result["report"]).read_bytes())
                self.assertFalse(report["geometry"]["parts"][1]["template_confirmed"])
                manifest=json.loads((root/"paths/manifest.json").read_bytes())
                self.assertEqual([p["id"] for p in manifest["parts"]],[board["id"]])
                self.assertEqual(manifest["skipped"][0]["status"],"held")
                notes=[t.plain_text() for t in ezdxf.readfile(out).modelspace().query('MTEXT[layer=="INFO"]')]
                self.assertTrue(any("试样展开" in n and params["basis"] in n and "生产刀版待签" in n for n in notes))
                self.assertFalse(any("模型尺寸，生产待核" in n for n in notes))
                cap_sheet=next(s for s in report["drawing"]["sheets"] if s["id"]==cap["id"])
                self.assertEqual(cap_sheet["dimension_values_mm"].count(8.25),1)
                self.assertIn(params["panel_spans_mm"][0],cap_sheet["dimension_values_mm"])

    def test_shell_needs_a_flap_source_even_with_a_known_slot(self):
        profile = invented_profile()
        profile["materials"]["Q-test"].pop("flap_allowance_mm")
        body = cq.Solid.makeBox(94.8,44.8,64.8).cut(cq.Solid.makeBox(90,40,60,(2.4,2.4,2.4)))
        spec = dict(name="半页箱 Q-test",process={"slot_mm":3.1})
        plan = shell_plan(body,spec,profile,"Q-test")
        self.assertEqual(plan["flap_basis"],"reference")
        self.assertAlmostEqual(plan["flap_mm"],20.75)
        self.assertTrue(plan["machine_hold_reasons"])
        spec["name"]="全页箱 Q-test"
        self.assertEqual(shell_plan(body,spec,profile,"Q-test")["status"],"review")
        spec["process"].update(confirmed=True,basis="本次虚构工单，核定双端摇盖",flap_mm=33.25)
        plan = shell_plan(body,spec,profile,"Q-test")
        self.assertEqual(plan["flap_basis"],"confirmed")
        self.assertAlmostEqual(plan["flap_mm"],33.25)

    def test_grade_must_match_a_complete_designation(self):
        table = {k:{} for k in ("Z9","Z9增强","Z9+X8","X8","B")}
        for label,expected in [("围框 Z9增强","Z9增强"),("围框 Z9+X8","Z9+X8"),
                               ("外箱 Z9 或 X8",None),("安装位 B",None),("外箱 B 楞","B")]:
            with self.subTest(name=label):
                self.assertEqual(material_code({"materials":table},{},[label]),expected)

    def test_cap_dimensions_use_score_centres_and_final_flange(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ,PACKAGING_CAD_CONFIG_DIR=tmp):
            root = Path(tmp)
            profile = invented_profile()
            profile["materials"]["Q-test"]["corrugated"] = True
            (root/"production-profile.json").write_text(json.dumps(profile),encoding="utf8")
            part = cq.Solid.makeBox(94.8,44.8,20.4).cut(cq.Solid.makeBox(90,40,18,(2.4,2.4,2.4)))
            assembly = cq.Assembly(name="packing assembly")
            assembly.add(part,name="天盖 Q-test")
            step = root/"cap.step"
            exportAssembly(assembly,str(step))
            spec = {"id":"Lid","name":"天盖 Q-test","role":"packaging","solid_indices":[1],
                    "method":"views","process":{"slot_mm":3.1},"model_review":True}
            job = root/"job.json"
            job.write_text(json.dumps({"step_sha256":digest(step),"parts":[spec]}),encoding="utf8")
            target = root/"sheet.dxf"
            result = build(SimpleNamespace(step=step,job=job,output=target,acad=None,oda=None,machine_paths=root/"paths"))
            self.assertEqual(result["production_status"],"ready_dimensions")
            measure = [round(float(d.get_measurement()),3) for d in ezdxf.readfile(target).modelspace().query("DIMENSION")]
            for value in (91.8,41.5,21.3,19.6,3.1):
                self.assertIn(value,measure)
            self.assertNotIn(91.8-3.1,measure)
            self.assertEqual(len(list((root/"paths").glob("*.dxf"))),1)

    def test_configured_slot_and_explicit_override_on_real_dxf_entities(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ,PACKAGING_CAD_CONFIG_DIR=tmp):
            root = Path(tmp)
            profile = invented_profile()
            profile.update(default_slot_mm=8.25)
            profile["materials"]["Q-test"]["corrugated"]=True
            (root/"production-profile.json").write_text(json.dumps(profile),encoding="utf8")
            shell = cq.Solid.makeBox(94.8,44.8,64.8).cut(cq.Solid.makeBox(90,40,60,(2.4,2.4,2.4)))
            asm = cq.Assembly(name="packing assembly").add(shell,name="半页箱 Q-test")
            step = root/"shell.step"
            exportAssembly(asm,str(step))
            for name,params,width in [("local_default",{},8.25),("work_order",{"slot_mm":4.75},4.75)]:
                part = dict(id="box",name="半页箱 Q-test",role="packaging",solid_indices=[1],method="views",
                            model_review=True,process=params)
                job = root/"job.json"
                job.write_text(json.dumps(dict(step_sha256=digest(step),parts=[part])),encoding="utf8")
                out = root/f"{name}.dxf"
                receipt = build(SimpleNamespace(step=step,job=job,output=out,acad=None,oda=None,machine_paths=None))
                entry, = receipt["production_parts"]
                self.assertEqual((entry["slot_source"],entry["slot_mm"],entry["slot_count"]),(name,width,6))
                if not params:
                    self.assertTrue(entry["machine_hold_reasons"])
                msp=ezdxf.readfile(out).modelspace()
                measured=[round(e.get_measurement(),5) for e in msp.query("DIMENSION")]
                self.assertEqual(measured.count(width),1)
                self.assertEqual(sum("本机默认" in e.plain_text() for e in msp.query('MTEXT[layer=="INFO"]')),int(not params))
