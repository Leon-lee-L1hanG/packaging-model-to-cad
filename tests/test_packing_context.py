from pathlib import Path
import sys
import unittest

import cadquery as cq

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from packing_context import classify_surrounding


def block(x,y,z,dx,dy,dz):
    return cq.Solid.makeBox(dx,dy,dz,cq.Vector(x,y,z))


class LayerIdentityTest(unittest.TestCase):
    def setUp(self):
        self.shapes=[
            block(5,5,10,60,82,50),  # contained product, top at 60
            block(-5,-5,0,100,100,5), block(-5,-5,80,100,100,5),
            block(0,0,5,5,90,75),  # verified left liner
            block(5,5,60,30,82,8), block(5,5,68,30,82,12),
            block(5,82,60,3,3,20),  # small accessory in the same end space
            block(-1,26,39,4,9,6),  # housing enters the left liner by three mm
        ]
        self.names=["Product","Carton floor","Carton lid","左衬板","零件32","零件32","Part09","提手"]

    def classify(self,products=(1,),carton=(2,3)):
        rows=[]
        for i,(s,n) in enumerate(zip(self.shapes,self.names),1):
            b=s.BoundingBox()
            rows.append(dict(solid_index=i,source_product_name=n,bbox_mm=[b.xmin,b.ymin,b.zmin,b.xmax,b.ymax,b.zmax]))
        return classify_surrounding(self.shapes,{"solids":rows}, product_ids=products,
                                    carton_ids=carton,packaging_ids=[4],hardware_ids=[8])

    def test_anonymous_stack_spans_actual_inner_and_outer_contacts(self):
        result=self.classify()
        self.assertEqual(set(result["inserts"]),{5,6})
        self.assertEqual(result["inserts"][5]["adjacent_layer_ids"],[6])
        self.assertEqual(result["inserts"][6]["carton_contact_ids"],[3])
        self.assertEqual(result["inserts"][5]["inner_contact_ids"],[1])
        self.assertEqual(set(result["unresolved"]),{7})
        self.assertIn("3 mm",result["notes"][4][0])
        self.assertNotIn("material",result["inserts"][5])

    def test_gap_and_named_component_withhold_stack(self):
        self.shapes[5]=self.shapes[5].translate((0,0,-1))
        self.assertFalse(self.classify()["inserts"])
        self.shapes[5]=self.shapes[5].translate((0,0,1))
        self.names[4]="电机控制器"
        self.assertFalse(self.classify()["inserts"])
        self.assertFalse(self.classify(carton=())["inserts"])

    def test_opening_never_inferred_from_hardware(self):
        self.shapes[7]=self.shapes[7].translate((-3,0,0))  # touches one face, no common volume
        result=self.classify()
        self.assertFalse(result["notes"])
        self.assertFalse(self.classify(products=(1,5,6))["inserts"])

    def test_same_packing_stack_in_a_different_orientation(self):
        self.shapes=[s.rotate((0,0,0),(0,1,0),90).translate((-250,100,50)) for s in self.shapes]
        result=self.classify()
        self.assertEqual(set(result["inserts"]),{5,6})
        self.assertEqual(result["inserts"][6]["name"],"右侧外层衬板")

    def test_oblique_assemblies_keep_spacers_and_hardware_depth(self):
        original = self.shapes
        for axis, angle in [((0,0,1),17), ((1,2,3),27)]:
            with self.subTest(axis=axis,angle=angle):
                self.shapes=[s.rotate((0,0,0),axis,angle).translate((37,-89,22)) for s in original]
                result=self.classify()
                self.assertEqual(set(result["inserts"]),{5,6})
                self.assertEqual(set(result["unresolved"]),{7})
                self.assertIn("3 mm",result["notes"][4][0])
