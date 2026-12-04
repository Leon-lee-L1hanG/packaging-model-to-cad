from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import ezdxf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from draw import build


class ChineseSheetText(unittest.TestCase):
    def test_generated_labels_and_notes_declare_the_reference_charset(self):
        with TemporaryDirectory() as folder:
            target = Path(folder) / "proof.dxf"
            build(SimpleNamespace(step=ROOT / "examples/fixture.step", job=ROOT / "examples/job.json",
                                  output=target, acad=None, oda=None, machine_paths=None))
            doc = ezdxf.readfile(target)
            all_text = [e for block in doc.blocks for e in block if e.dxftype() in ("TEXT", "MTEXT")]
            self.assertTrue(any(e.plain_text() == "客户名称" for e in all_text))
            self.assertTrue(any("珍珠棉" in e.plain_text() for e in all_text))
            for name, width in (("SHEET_TEXT", 1.), ("SHEET_DIM_TEXT", .667)):
                style = doc.styles.get(name)
                self.assertEqual(style.get_extended_font_data(), ("宋体", False, False))
                self.assertEqual([(tag.code, tag.value) for tag in style.get_xdata("ACAD")],
                                 [(1000, "宋体"), (1071, 34306)])
                self.assertAlmostEqual(style.dxf.width, width)
            for e in all_text:
                if any("\u3400" <= c <= "\u9fff" for c in e.plain_text()):
                    self.assertIn(e.dxf.style, ("SHEET_TEXT", "SHEET_DIM_TEXT"))


if __name__ == "__main__":
    unittest.main()
