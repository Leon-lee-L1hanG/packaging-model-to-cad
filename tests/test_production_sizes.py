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
    carton = dict(rule, use_material_flap_allowance=True)
    cap = dict(rule, body_to_cap_inner_t=[1.25, 1.5], cap_clearance_mm=[.7,.8], default_inner_height_mm=32.4)
    return dict(schema_version=1, sheet_limit_mm=[378, 173],
                materials={"Q-test":dict(aliases=["sample"], thickness_mm=2.4, seam_mm=17.8,
                                         end_trim_mm=1.7, flap_allowance_mm=[1.25, 2.25])},
                kinds=dict(half_box=carton,full_box=rule,sleeve=rule,top_cap=cap,bottom_cap=rule))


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
        self.assertEqual(inner["flap_basis"],"allowance")
        self.assertEqual(self.calc("full_box",[90,40,60])["status"],"review")
        full = self.calc("full_box",[90,40,60],measured_flaps_mm=[30,33.25])
        self.assertEqual(full["flap_basis"],"measured")
        self.assertAlmostEqual(full["pieces"][0]["blank_size_mm"][1],63.3+30+33.25)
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
        self.assertAlmostEqual(actual["flap_mm"], 20.75)
        self.assertEqual(actual["flap_basis"],"reference")
        self.assertTrue(actual["machine_hold_reasons"])
        self.assertEqual(self.calc("half_box", [90,40,60])["status"], "review")
        row["flap_allowance_mm"] = [.1,.2]
        self.assertEqual(self.calc("half_box", [90,40,60], seam_mm=16)["status"], "review")

    def test_whole_terminal_panel_uses_its_actual_order_on_each_blank(self):
        row = self.profile["materials"]["Q-test"]
        row["end_trim_mm"] = 2.5
        for count in (1,2):
            for short_first, final in ((False,39),(True,89.25)):
                plan = self.calc("sleeve",[91.75,41,59],datum="production",
                                 pieces=count,short_side_first=short_first)
                self.assertEqual(plan["status"],"calculated")
                for part in plan["pieces"]:
                    spans = part["panel_spans_mm"]
                    self.assertEqual(spans[-1],final)
                    self.assertAlmostEqual(part["blank_size_mm"][0],plan["seam_mm"]+sum(spans))
                self.assertEqual(plan["end_trim_mm"],2.5 if short_first else 2)
        for trim in (None,0):
            row["end_trim_mm"] = trim
            result = self.calc("half_box",[92,42.5,59],datum="production",measured_flaps_mm=[20,20])
            self.assertEqual(result["pieces"][0]["panel_spans_mm"][-1],42.5)
        row["end_trim_mm"] = .5
        self.assertEqual(self.calc("sleeve",[91,41,59],datum="production")["pieces"][0]["panel_spans_mm"][-1],40)

    def test_measured_flaps_override_allowances_and_determine_sheet_limit(self):
        self.profile["sheet_limit_mm"]=[378,100]
        hypothetical=self.calc("half_box",[90,40,60])
        self.assertEqual(hypothetical["status"],"review")
        native=self.calc("half_box",[90,40,60],measured_flaps_mm=[15.25,20])
        self.assertEqual(native["status"],"calculated")
        self.assertEqual(len(native["pieces"]),1)
        self.assertAlmostEqual(native["one_piece_size_mm"][1],98.55)
        self.assertEqual(native["flap_basis"],"measured")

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

    def test_matching_cap_can_take_a_quoted_production_depth(self):
        rule = self.profile["kinds"]["top_cap"]
        rule["body_cap_height_basis"] = "production"
        explicit = self.calc("top_cap", [90,40,22.5], datum="body_inner",body_thickness_mm=1.6)
        default = self.calc("top_cap", [90,40,None], datum="body_inner",body_thickness_mm=1.6)
        self.assertEqual(explicit["production_mm"][2],22.5)
        self.assertEqual(default["production_mm"][2],rule["default_inner_height_mm"])
        self.assertNotEqual(explicit["inner_mm"][2],22.5)
        self.assertEqual(self.calc("top_cap",explicit["inner_mm"])["pieces"],explicit["pieces"])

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
