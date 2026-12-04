from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

import cadquery as cq
import ezdxf

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from auto_carton import _dimensions, carton_groups, carton_row
from step_inventory import read_solids


def panels():
    def board(x,y,width,height):
        return cq.Solid.makeBox(width,height,2,cq.Vector(x,y,-1))
    def hinge(length,x,y,direction):
        return cq.Solid.makeCylinder(1,length,cq.Vector(x,y,0),cq.Vector(*direction))
    seam = hinge(74,10,3,(0,1,0))
    lower = hinge(35,15,0,(1,0,0))
    upper = hinge(35,15,80,(1,0,0))
    tab = board(0,0,10,80).fuse(seam).clean()
    wall = board(10,0,45,80).cut(seam).fuse(lower,upper).clean()
    bottom = board(15,-20,35,20).cut(lower,cq.Solid.makeCylinder(2,2,cq.Vector(25,-12,-1))).clean()
    top = board(15,80,35,20).cut(upper).clean()
    return tab,wall,bottom,top


class AutomaticCartonTest(unittest.TestCase):
    def test_distinct_flap_depth_and_wall_span_each_have_one_dimension(self):
        drawing=ezdxf.new().modelspace()
        # Two wall widths repeat. The narrow panels have different crease elevations.
        for i,(low,high,lower_flap,upper_flap) in enumerate([(12,96,12,12),(15,91,8,20)]*2):
            x0,x1 = 60*i+2,60*i+58
            for y in (low,high):
                drawing.add_line((x0,y),(x1,y),dxfattribs={"layer":"FOLD"})
            drawing.add_line((x0-2,20),(x0-2,85),dxfattribs={"layer":"FOLD"})
            for y in (low-lower_flap,high+upper_flap):
                # The cut edge can be wider than the actual hinge cylinder.
                drawing.add_line((x0-1,y),(x1+1,y),dxfattribs={"layer":"CUT"})
        heights = [abs(d["p1"][1]-d["p2"][1]) for d in _dimensions(drawing) if d["type"]=="y"]
        self.assertCountEqual(heights,[12,8,20,84,76])

    def test_state_selection_and_ambiguous_same_name_families(self):
        p={1:[["source","FEFCO 0230","Closed"]],2:[["source","FEFCO 0230","Closed"]],
           3:[["source","FEFCO 0230","Opened"]],4:[["source","FEFCO 0230","Plano"]]}
        self.assertEqual(carton_groups({},p),{"FEFCO 0230":[1,2]})
        self.assertEqual(carton_groups({1:"glue tab",2:"glue flap"},p),{})
        p[5]=[["other","FEFCO 0230","Closed"]]
        self.assertEqual(carton_groups({},p),{})
        overlap={1:[["source","FEFCO 0230","Closed"],["source","FEFCO 0201","Closed"]]}
        self.assertEqual(carton_groups({},overlap),{})

    def test_each_named_sleeve_state_keeps_its_own_panels_and_qty(self):
        names = {1:"钉舌",2:"长壁板",3:"钉舌",4:"长壁板"}
        paths = {i:[["装运包装","双片接围框 "+("A" if i<=2 else "B"),"Closed"]]
                 for i in names}
        paths[5] = [["装运包装","双片接围框 A","Plano"]]
        self.assertEqual(carton_groups(names,paths), {"双片接围框 A":[1,2],"双片接围框 B":[3,4]})
        self.assertEqual(carton_row("双片接围框 A",[1,2],names,list(panels())[:2])["part_type"],"sleeve")

    def test_reordered_native_flat_pairs_same_name_flaps_by_hinge_and_end(self):
        tab, wall, lower, upper = panels()
        names={1:"Glue Tab",2:"Front Wall",3:"Flap",4:"Flap"}
        formed=[tab.rotate((10,0,0),(10,1,0),90),wall,lower.rotate((0,0,0),(1,0,0),90),
                upper.rotate((0,80,0),(1,80,0),-90)]
        family="FEFCO 0210 B-flute"
        with TemporaryDirectory() as temp:
            work=Path(temp)
            flat=work/"choice.step"
            state=cq.Assembly(name="Plano")
            # STEP labels for two independently assembled panels are identical.
            for key,name,body in [("north","Flap",upper),("seam","Glue Tab",tab),
                                  ("south","Flap",lower),("main","Front Wall",wall)]:
                state.add(cq.Assembly(name=key).add(body,name=name))
            cq.Assembly(name=family).add(state).export(str(flat))
            fn={}
            shapes=read_solids(flat,[],fn)
            row=carton_row(family,[1,2,3,4],names,formed,flat)
            self.assertEqual(row["method"],"native_carton",row.get("notes"))
            aligned=[cq.Solid(shapes[i-1]).Center() for i in row["process"]["flat_indices"]]
            for got,wanted in zip(aligned,(tab,wall,lower,upper)):
                self.assertAlmostEqual((got-wanted.Center()).Length,0,places=6)
            self.assertGreater(row["process"]["flat_x_axis"][0],.9999)
            self.assertTrue(row["auto_feature_dimensions"])
            self.assertTrue(row["dimensions"])
            # A leaf name alone cannot account for two occurrences at a single end.
            wrong=[*formed[:2],formed[3],formed[3]]
            bad=carton_row(family,[1,2,3,4],names,wrong,flat)
            self.assertEqual(bad["method"],"views")
            self.assertIn("展开待核",bad["notes"])
        review=carton_row(family,[1,2,3,4],names,formed)
        self.assertEqual(review["method"],"views")
        self.assertNotIn("process",review)
