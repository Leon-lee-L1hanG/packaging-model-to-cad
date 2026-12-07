from argparse import Namespace
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

import cadquery as cq
from cadquery.occ_impl.exporters.assembly import exportAssembly
import ezdxf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from auto_job import auto_draw, leaf_class, profile_or_views


class FromAttachmentTest(TestCase):
    def test_named_formed_cartons_and_divider_assembly_evidence(self):
        for name in ("全页箱", "全頁箱", "全叠箱", "半頁箱", "半翼箱"):
            with self.subTest(name=name):
                self.assertEqual(leaf_class({"source_product_name":name}), "packaging")
                self.assertEqual(profile_or_views(None, name)["method"], "views")
        for paths,expected in [
            ([["装配", "包装内衬"]], "packaging"),
            ([["装配", "包裝組件"]], "packaging"),
            ([["装配", "设备组件", "内衬"]], "product"),
            ([["裝配", "產品組件", "包裝內襯"]], "product"),
            ([["装配", "包装内衬"], ["装配", "产品"]], "product"),
            ([["装配", "包装内衬"], ["装配", "未定"]], "unknown"),
            ([["装配", "包装机"]], "unknown"),
            ([["产品包装方案"]], "unknown"),
            ([["装配"]], "unknown"),
            ([], "unknown"),
        ]:
            with self.subTest(paths=paths):
                self.assertEqual(leaf_class({"source_product_name":"隔板",
                                             "source_assembly_paths":paths}), expected)

    def test_native_roles_cutouts_and_blank_material_without_a_job(self):
        scene = cq.Assembly(name="transport")
        product = cq.Assembly(name="产品组件")
        block = cq.Solid.makeBox(28, 20, 15)
        product.add(block, name="泡棉护垫")
        scene.add(product)
        plate = cq.Workplane("XY").rect(120, 65).extrude(4).val()
        slotted = cq.Workplane("XY").rect(120, 65).slot2D(36, 8).extrude(4).val()
        scene.add(plate, loc=cq.Location(cq.Vector(0, 0, -9)), name="平卡")
        scene.add(slotted, loc=cq.Location(cq.Vector(0, 0, 45)), name="手挽孔侧板")
        handle = cq.Compound.makeCompound([cq.Solid.makeBox(20, 6, 3),
                                           cq.Solid.makeBox(8, 3, 2, cq.Vector(6, 1, 4))])
        scene.add(handle, loc=cq.Location(cq.Vector(0, 0, 63)), name="手挽扣")
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            step = work / "test.step"
            exportAssembly(scene, str(step))
            args = Namespace(source=step, output=work / "panels.dxf", flat=None, acad=None, oda=None)
            result = auto_draw(args)
            self.assertEqual(result["status"], "review")
            self.assertEqual(result["sheets"], 2)
            report = json.loads(Path(result["report"]).read_bytes())["geometry"]
            self.assertEqual({p["name"]:p["holes"] for p in report["parts"]}, {"平卡":0, "手挽孔侧板":1})
            self.assertEqual({p["reason"]:len(p["source_solids"]) for p in report["excluded_parts"]},
                             {"product":1, "reference":2})
            doc = ezdxf.readfile(result["drawing"])
            notes = [e.plain_text() for e in doc.modelspace().query('MTEXT[layer=="INFO"]')]
            self.assertEqual(len(notes), 2)
            self.assertTrue(all("材质：\n" in s and "实测厚度" in s for s in notes))

    def test_only_product_returns_inventory_without_a_drawing(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            step = work / "a.step"
            product = cq.Assembly(name="产品")
            product.add(cq.Solid.makeBox(70, 45, 4), name="平卡")
            exportAssembly(product, str(step))
            result = auto_draw(Namespace(source=step, output=work/"a.dxf", flat=None, acad=None, oda=None))
            self.assertEqual(result["status"], "no_packaging")
            self.assertIsNone(result["drawing"])
            self.assertTrue(Path(result["job"]).is_file())
            self.assertFalse((work/"a.dxf").exists())

    def test_unnamed_divider_requires_full_shape_and_shared_locator(self):
        def divider(notch):
            board = cq.Solid.makeBox(40,4,30)
            return board.cut(cq.Solid.makeBox(4,8,10,cq.Vector(notch,-2,22)))
        scene = cq.Assembly(name="shipping")
        board = divider(7)
        scene.add(board, name="divider")
        scene.add(divider(7).translate((0,20,0)), name="Part1")
        scene.add(divider(12).translate((0,40,0)), name="Part2")
        scene.add(divider(7).translate((120,0,0)), name="Part3")
        scene.add(cq.Solid.makeBox(4,100,30,cq.Vector(-4,0,0)), name="liner")
        product = cq.Assembly(name="product components")
        product.add(divider(7).translate((0,60,0)),name="Part4")
        scene.add(product)
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            step = work/"assembly.step"
            exportAssembly(scene,str(step))
            result = auto_draw(Namespace(source=step,output=work/"drawing.dxf",flat=None,acad=None,oda=None))
            report = json.loads(Path(result["report"]).read_bytes())["geometry"]
            self.assertEqual({p["name"]:p["quantity"] for p in report["parts"]},{"divider":2,"liner":1})
            excluded = {e["reason"]:len(e["source_solids"]) for e in report["excluded_parts"]}
            self.assertEqual(excluded,{"unknown":2,"product":1})

    def test_rotated_foam_instances_keep_holes_and_distinct_tooling(self):
        def foam(hole_x):
            return (cq.Workplane("XY").rect(86,47).moveTo(hole_x,7).circle(3).extrude(14).val())
        scene = cq.Assembly(name="transport")
        scene.add(foam(17),name="EPE_A")
        scene.add(foam(17).rotate((0,0,0),(1,2,3),27).translate((0,110,0)),name="EPE_B")
        scene.add(foam(12).translate((0,220,0)),name="EPE_C")
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            step = work/"foam.step"
            exportAssembly(scene,str(step))
            # XCAF leaf definitions can share a product name in an engineering assembly.
            data=step.read_bytes()
            for label in (b"EPE_A",b"EPE_B",b"EPE_C"):
                self.assertIn(label,data)
                data=data.replace(label,b"EPE")
            step.write_bytes(data)
            result=auto_draw(Namespace(source=step,output=work/"foam.dxf",flat=None,acad=None,oda=None))
            parts=json.loads(Path(result["report"]).read_bytes())["geometry"]["parts"]
            self.assertEqual(sorted(p["quantity"] for p in parts),[1,2])
            self.assertTrue(all(p["holes"]==1 and len(p["views"])==4 for p in parts))
            group=next(p for p in parts if p["quantity"]==2)
            self.assertEqual(len(group["instance_residuals_mm3"]),2)
