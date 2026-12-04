import sys
import unittest
from pathlib import Path

import cadquery as cq

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from auto_pallet import pallet_groups


def add_piece(solids,rows,name,size,pos,path):
    solid=cq.Workplane("XY").box(*size,centered=(False,False,False)).val().translate(pos)
    solids.append(solid)
    x,y,z=pos
    w,d,h=size
    rows.append({"solid_index":len(solids),"valid":True,"source_product_name":name,
                 "source_assembly_paths":[path],"bbox_mm":[x,y,z,x+w,y+d,z+h]})


class AutoPalletTest(unittest.TestCase):
    def stack(self,path,float_deck=0):
        solids,rows=[],[]
        add_piece(solids,rows,"面板",(180,140,8),(0,0,28+float_deck),path)
        for x in (0,160):
            for y in (0,120):
                add_piece(solids,rows,"脚墩",(20,20,22),(x,y,6),path)
        for x,name in [(0,"上下拉板"),(160,"")]:
            add_piece(solids,rows,name,(20,140,6),(x,0,0),path)
        return solids,{"solids":rows}

    def test_unnamed_stack_needs_shape_support_and_matching_names(self):
        solids,inventory=self.stack(["方案.ics"])
        pallet,=pallet_groups(solids,inventory,set())
        self.assertEqual(pallet["solid_indices"],list(range(1,8)))
        self.assertEqual([r["name"] for r in pallet["pallet_bom"]["rows"]],["面板","脚墩","上下拉板"])
        self.assertEqual([r["solid_indices"] for r in pallet["pallet_bom"]["rows"]],[[1],[2,3,4,5],[6,7]])
        self.assertEqual([d["type"] for d in pallet["dimensions"]],["x","x","y"])
        for path,float_deck in [(["方案.ics"],5),(["产品"],0),(["设备托盘"],0)]:
            solids,inventory=self.stack(path,float_deck)
            self.assertEqual(pallet_groups(solids,inventory,set()),[])

    def test_named_whole_pallet_isolated_from_hardware_and_product(self):
        path=["整套装配","栈板组件"]
        solids,inventory=self.stack(path)
        add_piece(solids,inventory["solids"],"螺钉",(2,2,4),(20,20,0),path)
        add_piece(solids,inventory["solids"],"机柜门",(20,100,30),(0,0,36),path+["产品"])
        pallet,=pallet_groups(solids,inventory,{})
        self.assertEqual(pallet["solid_indices"],list(range(1,8)))
        loose,items=[],[]
        add_piece(loose,items,"托盘驱动电机",(18,15,10),(0,0,0),["装配"])
        self.assertEqual(pallet_groups(loose,{"solids":items},set()),[])
