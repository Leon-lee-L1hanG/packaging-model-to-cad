from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import cadquery as cq
from cadquery.occ_impl.exporters.assembly import exportAssembly

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from step_inventory import inventory


class InventoryNamesTest(unittest.TestCase):
    def test_parent_assembly_names_follow_the_individual_placement(self):
        scene = cq.Assembly(name="Scene")
        shared = cq.Solid.makeBox(12, 10, 4)
        for group, x in (("product", 20), ("packaging", 80)):
            branch = cq.Assembly(name=group)
            branch.add(shared, name="item")
            scene.add(branch, loc=cq.Location(cq.Vector(x, 0, 0)))
        with TemporaryDirectory() as temp:
            path = Path(temp) / "nested.step"
            self.assertTrue(exportAssembly(scene, str(path)))
            rows = inventory(path)["solids"]
        by_position = {round(s["bbox_mm"][0]): s["source_assembly_paths"] for s in rows}
        self.assertEqual(by_position, {20: [["Scene","product"]], 80: [["Scene","packaging"]]})

    def test_same_size_different_products_and_multisolid_leaf(self):
        assembly = cq.Assembly(name="ShippingAssembly")
        for name, x in (("PadA", 20), ("PadB", 50)):
            pad = cq.Solid.makeBox(12, 10, 4)
            assembly.add(pad, name=name, loc=cq.Location(cq.Vector(x, 0, 0)))
        compound = cq.Compound.makeCompound([
            cq.Solid.makeBox(6, 8, 5, cq.Vector(x, 0, 0)) for x in (80, 110)
        ])
        assembly.add(compound, name="MultipleSolids")
        with TemporaryDirectory() as temp:
            path = Path(temp) / "named.step"
            self.assertTrue(exportAssembly(assembly, str(path)))
            result = inventory(path)
        by_position = {round(b["bbox_mm"][0]): b.get("source_product_name") for b in result["solids"]}
        self.assertEqual(by_position, {20: "PadA", 50: "PadB", 80: None, 110: None})
        for body in result["solids"]:
            if round(body["bbox_mm"][0]) in (80, 110):
                self.assertIn("MultipleSolids", body["source_assembly_paths"][0])
