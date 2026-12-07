from argparse import Namespace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import cadquery as cq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from draw import build
from part_categories import packaging_identity
from step_inventory import inventory


class PackagingIdentityTests(unittest.TestCase):
    def test_product_names_and_placed_assembly_paths_take_precedence(self):
        row = {"name":"产品护垫", "solid_indices":[1], "selection_basis":"工单中的保护垫"}
        for src in ("电机本体","产品箱体","包装机","MotorHousing"):
            self.assertFalse(packaging_identity(row,{1:src},{},set())[0], src)
        for src in ("产品托","产品护垫","电机护角","ProductTray"):
            self.assertTrue(packaging_identity(row,{1:src},{1:[["产品包装方案"]]},set())[0], src)
        self.assertFalse(packaging_identity(row,{1:"NONE"},{1:[["方案.ics","产品"]]},set())[0])
        self.assertFalse(packaging_identity(row,{1:"产品托"},{}, {1})[0])
        self.assertFalse(packaging_identity({"name":"零件7","solid_indices":[1]}, {1:"NONE"},{},set())[0])
        divider = {"name":"隔板", "solid_indices":[1]}
        self.assertTrue(packaging_identity(divider,{1:"隔板"},{1:[["装配","包装内衬"]]},set())[0])
        self.assertFalse(packaging_identity(divider,{1:"隔板"},{1:[["装配"]]},set())[0])
        self.assertFalse(packaging_identity(divider,{1:"隔板"},{1:[["设备组件","包装内衬"]]},set())[0])

    def test_same_job_retains_only_manufacturing_parts(self):
        with TemporaryDirectory() as folder:
            work = Path(folder)
            pad = cq.Workplane("XY").box(42,26,4)
            payload = cq.Assembly(name="Product")
            payload.add(pad, name="PartA")
            source = cq.Assembly(name="ShippingAssembly")
            source.add(payload, loc=cq.Location(cq.Vector(-80,0,0)))
            source.add(cq.Workplane("XY").box(42,26,4), name="ProductTray", loc=cq.Location(cq.Vector(30,0,0)))
            source.add(cq.Workplane("XY").box(13,17,2), name="Part7")
            step = work/"case.step"
            source.save(str(step))
            info = inventory(step)
            rows = {round((s["bbox_mm"][0]+s["bbox_mm"][3])/2):s for s in info["solids"]}
            def item(idx, key, **fields):
                return dict(id=key, role="packaging",solid_indices=[rows[idx]["solid_index"]],method="profile",**fields)
            job = dict(step_sha256=info["step_sha256"],parts=[
                item(-80,"mistake",name="泡棉护垫",material="瓦楞板",selection_basis="操作人误选的编号"),
                item(30,"protection",name="产品护垫",material="蜂窝板"),
                item(0,"unsure",name="零件7")])
            args = Namespace(step=step,job=work/"job.json",output=work/"first.dxf",
                             machine_paths=work/"paths",acad=None,oda=None)
            args.job.write_text(json.dumps(job,ensure_ascii=False),encoding="utf8")
            receipt = build(args)
            report = json.loads(Path(receipt["report"]).read_bytes())["geometry"]
            self.assertEqual([part["id"] for part in report["parts"]],["protection"])
            skipped = {r["id"]:r for r in report["excluded_parts"]}
            self.assertIn("产品",skipped["mistake"]["detail"])
            self.assertEqual(skipped["unsure"]["reason"],"selection_unverified")
            self.assertEqual(receipt["sheets"],1)
            manifest = json.loads((args.machine_paths/"manifest.json").read_bytes())
            self.assertEqual([p["id"] for p in manifest["parts"]],["protection"])
            # A later explicit product row also vetoes earlier manual relabelling.
            job["parts"] = [job["parts"][1],dict(job["parts"][1],id="payload",role="product")]
            args.job.write_text(json.dumps(job,ensure_ascii=False),encoding="utf8")
            args.output, args.machine_paths = work/"none.dxf",work/"no-paths"
            with self.assertRaisesRegex(ValueError, "已明确为被包产品"):
                build(args)
            self.assertFalse(args.output.exists())
            self.assertFalse(args.machine_paths.exists())
