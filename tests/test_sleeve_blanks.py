import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from model_geometry import blank


class SleeveBlankTests(unittest.TestCase):
    def pattern(self, a, b, height, **options):
        model = {"kind":"sleeve","outside_mm":[a+5,b+5,height],"midplane_mm":[a,b],"wall_mm":5}
        process = {"seam_mm":40,"panel_spans_mm":[a,b],"height_mm":height, **options}
        return blank(model, process)

    def test_threshold_uses_complete_production_blank_including_one_tab(self):
        for a, b, height, pieces, piece_length, clearance in [
            (750,480,1700,1,2500,True),     # Both exactly at the limit.
            (750.1,480,1700,2,1270.1,True),
            (800,480,1600,2,1320,True),
            (720,460,1800,2,1220,False),
            (800,480,1800,2,1320,False),
        ]:
            with self.subTest(a=a,b=b,height=height):
                pts, folds, report = self.pattern(a,b,height)
                self.assertEqual(report["pieces_per_instance"],pieces)
                self.assertEqual(report["seam_side"],"left")
                self.assertAlmostEqual(report["one_piece_size_mm"][0],2*(a+b)+40)
                self.assertAlmostEqual(max(x for x,_ in pts),piece_length)
                self.assertEqual(report["blank_size_mm"],[piece_length,height])
                self.assertEqual(not report["stock_warning"],clearance)
                x_folds = [40,40+a] if pieces==2 else [40,40+a,40+a+b,40+2*a+b]
                self.assertEqual(folds,[((x,0),(x,height)) for x in x_folds])
                self.assertEqual(len(pts),2*(len(x_folds)+2))

    def test_compensations_can_trigger_split(self):
        model = {"kind":"sleeve","outside_mm":[735,480,1400],"midplane_mm":[730,475],"wall_mm":5}
        _, _, result = blank(model,{"seam_mm":40,"panel_adjust_mm":[15,15],"height_adjust_mm":-2})
        self.assertEqual(result["one_piece_size_mm"],[2510,1398])
        self.assertEqual(result["blank_size_mm"],[1275,1398])
        self.assertEqual(result["pieces_per_instance"],2)

    def test_explicit_construction_and_side(self):
        _, left, info = self.pattern(600,400,700,pieces_per_instance=2)
        self.assertEqual(info["blank_size_mm"],[1040,700])
        self.assertEqual([a[0] for a,b in left],[40,640])
        _, right, info = self.pattern(600,400,700,pieces_per_instance=2,seam_side="right")
        self.assertEqual([a[0] for a,b in right],[400,1000])
        self.assertEqual(info["blank_size_mm"][0]-right[-1][0][0],40)
        with self.assertRaisesRegex(ValueError,"两片接"):
            self.pattern(800,480,1600,pieces_per_instance=1)
        with self.assertRaisesRegex(ValueError,"seam_side"):
            self.pattern(600,400,700,seam_side="unknown")


if __name__ == "__main__":
    unittest.main()
