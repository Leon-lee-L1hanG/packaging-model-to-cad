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
from production_parts import material_code
from step_inventory import digest
from test_production_sizes import invented_profile


class ProductionPartTest(unittest.TestCase):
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
