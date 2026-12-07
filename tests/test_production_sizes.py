import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from production_sizes import calculate_production, load_production_profile


def invented_profile():
    # Deliberately synthetic board grade, coefficients and limits.
    rule = dict(outer_from_inner_t=[1.5, 1.25, 2.75], production_from_inner_t=[.75, .625, 1.375])
    carton = dict(rule, flap_width_factor=.5, flap_thickness_factor=.125, use_material_flap_allowance=True)
    cap = dict(rule, body_to_cap_inner_t=[1.25, 1.5], cap_clearance_mm=[.7,.8], default_inner_height_mm=32.4)
    return dict(schema_version=1, sheet_limit_mm=[378, 173],
                materials={"Q-test":dict(aliases=["sample"], thickness_mm=2.4, seam_mm=17.8,
                                         end_trim_mm=1.7, flap_allowance_mm=[1.25, 2.25])},
                kinds=dict(half_box=carton, full_box=dict(carton, flap_width_factor=.8,
                           use_material_flap_allowance=False), sleeve=rule, top_cap=cap, bottom_cap=rule))


class ProductionSizeTest(TestCase):
    def setUp(self):
        self.profile = invented_profile()

    def calc(self, kind, values, **kw):
        return calculate_production(self.profile, kind, "SAMPLE", values, **kw)

    def test_inner_outer_and_press_datums_agree(self):
        inner = self.calc("half_box", [90,40,60])
        self.assertEqual(inner["status"], "calculated")
        for key, datum in [("outer_mm","outer"),("production_mm","production")]:
            other = self.calc("half_box", inner[key], datum=datum)
            for field in ("panel_spans_mm","blank_size_mm"):
                for x,y in zip(other["pieces"][0][field], inner["pieces"][0][field], strict=True):
                    self.assertAlmostEqual(x, y)
        self.assertEqual(inner["flap_mm"], 22)
        self.assertAlmostEqual(self.calc("full_box", [90,40,60])["flap_mm"], 32.3)
        self.assertAlmostEqual(inner["pieces"][0]["blank_size_mm"][1], 107.3)

    def test_threshold_checked_before_trim_and_trim_only_once_per_piece(self):
        single = self.calc("sleeve", [90,40,60])
        self.assertEqual(len(single["pieces"]), 1)
        nominal = single["one_piece_size_mm"]
        a,b,_ = single["production_mm"]
        self.assertEqual(single["pieces"][0]["panel_spans_mm"], [a,b,a,b-1.7])
        self.profile["sheet_limit_mm"] = list(nominal)
        self.assertEqual(len(self.calc("sleeve", [90,40,60])["pieces"]), 1)
        self.profile["sheet_limit_mm"][0] -= .1
        split = self.calc("sleeve", [90,40,60])
        self.assertEqual(len(split["pieces"]), 2)
        for sheet in split["pieces"]:
            self.assertEqual(sheet["panel_spans_mm"], [a,b-1.7])
            self.assertAlmostEqual(sheet["blank_size_mm"][0], 17.8+a+b-1.7)
        self.assertEqual(self.calc("sleeve", [90,40,60], pieces=1)["status"],"review")
        self.profile["sheet_limit_mm"] = [400,50]
        held = self.calc("sleeve", [90,40,60])
        self.assertEqual(held["status"], "review")
        self.assertEqual(len(held["pieces"]), 2)

    def test_blank_rows_and_unsatisfied_rounding_range(self):
        row = self.profile["materials"]["Q-test"]
        row.update(end_trim_mm=None, seam_mm=None, flap_allowance_mm=None)
        actual = self.calc("half_box", [90,40,60], seam_mm=16)
        self.assertEqual(actual["end_trim_mm"], 0)
        self.assertEqual(actual["seam_mm"], 16)
        self.assertAlmostEqual(actual["flap_mm"], 20.3)
        self.assertEqual(self.calc("half_box", [90,40,60])["status"], "review")
        row["flap_allowance_mm"] = [.1,.2]
        self.assertEqual(self.calc("half_box", [90,40,60], seam_mm=16)["status"], "review")

    def test_cap_fit_applies_once_and_shortens_only_end_flange(self):
        fit = self.calc("top_cap", [90,40,None], datum="body_inner", body_thickness_mm=1.6)
        self.assertEqual(fit["status"], "calculated")
        for actual, expected in zip(fit["inner_mm"], [92.7, 43.2, 32.4]):
            self.assertAlmostEqual(actual,expected)
        from_own_outer = self.calc("top_cap", fit["outer_mm"], datum="outer")
        self.assertEqual(from_own_outer["pieces"], fit["pieces"])
        p = fit["pieces"][0]
        self.assertAlmostEqual(p["last_flap_mm"],fit["production_mm"][2]-1.7)
        self.assertAlmostEqual(p["blank_size_mm"][0],fit["one_piece_size_mm"][0]-1.7)
        self.assertAlmostEqual(p["blank_size_mm"][1],fit["one_piece_size_mm"][1])

    def test_invalid_stock_grade_or_configure_file(self):
        self.profile["materials"]["conflicting"] = dict(self.profile["materials"]["Q-test"])
        self.assertEqual(self.calc("half_box", [90,40,60])["status"], "review")
        with TemporaryDirectory() as tmp:
            p = Path(tmp)/"local.json"
            self.assertIsNone(load_production_profile(p))
            p.write_text(json.dumps(self.profile), encoding="utf8")
            self.assertEqual(load_production_profile(p), self.profile)
            p.write_text('{"k":1,"k":2}', encoding="utf8")
            with self.assertRaises(ValueError):
                load_production_profile(p)
