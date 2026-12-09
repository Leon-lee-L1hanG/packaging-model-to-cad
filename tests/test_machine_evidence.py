import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

import ezdxf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from draw import build
from model_geometry import blank


class MachineEvidenceTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.args = SimpleNamespace(step=ROOT / "examples/fixture.step", job=self.directory / "job.json",
                                    output=self.directory / "sheet.dxf", machine_paths=self.directory / "paths",
                                    acad=None, oda=None)
        self.job = json.loads((ROOT / "examples/job.json").read_bytes())

    def save(self, parts):
        self.args.job.write_text(json.dumps({**self.job, "parts":parts}), encoding="utf8")

    def test_pending_or_nontext_process_source_cannot_confirm_fold_geometry(self):
        model = {"kind":"sleeve","outside_mm":[100,120,200],"midplane_mm":[96,116],"wall_mm":4}
        for value in (None, False, [], {}, "  ", "待核", "None"):
            with self.subTest(value=value):
                _, _, info = blank(model, {"seam_mm":20,"basis":value,"confirmed":True})
                self.assertFalse(info["template_confirmed"])
                self.assertEqual(info["process_basis"], "")

    def test_missing_fold_source_leaves_no_machine_files_but_allows_review_drawing(self):
        board, sleeve = self.job["parts"][:2]
        sleeve["process"]["basis"] = None
        self.save([board, sleeve])
        with self.assertRaisesRegex(ValueError, "P2.*process.basis"):
            build(self.args)
        self.assertFalse(self.args.machine_paths.exists())
        self.assertFalse(self.args.output.exists())
        self.args.machine_paths = None
        build(self.args)
        notes = [e.plain_text() for e in ezdxf.readfile(self.args.output).modelspace().query('MTEXT[layer=="INFO"]')]
        self.assertTrue(any("规格：" in text and "每片左钉条" in text and "生产待核" in text for text in notes))

    def test_customer_quantity_override_is_traced_in_cut_manifest(self):
        board = self.job["parts"][0]
        board.update(quantity=9, quantity_basis="   ")
        self.save([board])
        with self.assertRaisesRegex(ValueError,"P1.*9.*1.*quantity_basis"):
            build(self.args)
        self.assertFalse(self.args.machine_paths.exists())
        board["quantity_basis"] = "本单指定每套九片挡板"
        self.save([board])
        build(self.args)
        manifest = json.loads((self.args.machine_paths / "manifest.json").read_bytes())
        item, = manifest["parts"]
        self.assertEqual(item["quantity"], 9)
        self.assertEqual(item["quantity_basis"], board["quantity_basis"])
        paths = ezdxf.readfile(self.args.machine_paths / item["file"])
        self.assertEqual(paths.units, 4)
        self.assertTrue(all(e.dxf.layer == "CUT" for e in paths.modelspace()))

    def test_measured_clearance_holds_only_that_parts_toolpath(self):
        board, sleeve = self.job["parts"][:2]
        note = "扣壳与本板相交约 3.5 mm，装配让位尺寸待核。"
        board["notes"] = note  # Existing jobs emitted this note before the structured field.
        self.save([board])
        with self.assertRaisesRegex(ValueError, "3.5 mm"):
            build(self.args)
        self.assertFalse(self.args.machine_paths.exists())
        board.update(notes="", machine_hold_reasons=[note])
        self.save([board, sleeve])
        build(self.args)
        manifest = json.loads((self.args.machine_paths / "manifest.json").read_bytes())
        self.assertEqual([p["id"] for p in manifest["parts"]], [sleeve["id"]])
        held, = manifest["skipped"]
        self.assertEqual((held["id"], held["status"], held["reason"]), (board["id"], "held", note))
        self.assertEqual(len(list(self.args.machine_paths.glob("*.dxf"))),1)


if __name__ == "__main__":
    unittest.main()
