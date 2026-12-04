from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from flute_marks import _flute_spec


class FormedSleeveTest(unittest.TestCase):
    def test_unknown_stock_allows_formed_geometry_review(self):
        for method in ("views", "section"):
            part = {"id": "A", "name": "围框", "method": method}
            with self.subTest(method=method):
                self.assertIsNone(_flute_spec(part, {"material": "待核"}))
                self.assertEqual(_flute_spec(part, {"material": "瓦楞纸板"})["angle_deg"], 90)

    def test_unknown_stock_does_not_bypass_flat_sleeve_or_explicit_flute_request(self):
        part = {"id": "A", "name": "围框", "method": "sleeve"}
        with self.assertRaisesRegex(ValueError, "材质"):
            _flute_spec(part, {"material": "待核"})
        part["method"] = "views"
        with self.assertRaisesRegex(ValueError, "材质"):
            _flute_spec(part, {"material": "待核", "flute": {"view": "front"}})
