import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import cadquery as cq
from cadquery.occ_impl.exporters.assembly import exportAssembly
import ezdxf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from doubao_step import batch, file_hash, step_pairs


class DoubaoBatchTest(TestCase):
    def test_pairs_case_insensitive_across_step_extensions(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            model = directory / "Box.stp"
            flat = directory / "box-FLAT.STEP"
            flat.touch()
            with self.assertRaisesRegex(ValueError, "缺少同名"):
                step_pairs(directory)
            model.touch()
            self.assertEqual(step_pairs(directory), [(model, flat)])
            (directory / "box.step").touch()
            with self.assertRaisesRegex(ValueError, "同名输入"):
                step_pairs(directory)

    def test_bad_model_does_not_lose_good_dxf_or_overwrite_prior_batch(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            src, dest = root/"models", root/"output"
            src.mkdir()
            (src/"bad.stp").write_text("invalid", encoding="ascii")
            scene = cq.Assembly(name="assembly")
            scene.add(cq.Solid.makeBox(78, 36, 5), name="平卡")
            exportAssembly(scene, str(src/"good.step"))
            first = batch(src, dest)
            output = Path(first["archive"])
            first_digest = file_hash(output)
            with ZipFile(output) as packed:
                bad, good = json.loads(packed.read("results.json"))
                self.assertEqual(bad["status"], "error")
                self.assertEqual(good["source_sha256"], file_hash(src/"good.step"))
                self.assertEqual((good["sheets"], good["quantity"]), (1, 1))
                self.assertEqual(sorted(packed.namelist()), sorted(["results.json",good["drawing"],good["report"]]))
                file = Path(packed.extract(good["drawing"], root/"returned"))
                self.assertEqual(file_hash(file), good["drawing_sha256"])
                self.assertEqual(ezdxf.readfile(file).units, 4)
            self.assertNotEqual(batch(src, dest)["archive"], str(output))
            self.assertEqual(first_digest, file_hash(output))
