from argparse import Namespace
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cadquery as cq
import ezdxf
from ezdxf import bbox

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from production_native import _axis_map, _measure_enclosure, _moved_section, native_slots, reshape_native
from test_production_sizes import invented_profile


def rectangle(x0, y0, x1, y1):
    path = cq.Workplane("XY", origin=((x0+x1)/2, (y0+y1)/2, 0)).rect(x1-x0,y1-y0)
    return cq.Face.makeFromWires(path.val())


def invented_blank(ends, widths=(91,41,91,41)):
    # Four walls and independent side flaps, with just one physical hand slot.
    panels = [rectangle(0, 4, 15, 56)]
    scores = []
    x = 15
    for i, width in enumerate(widths):
        wall = rectangle(x, 0, x+width, 60)
        if i == 0:
            hole = cq.Workplane("XY", origin=(x+width/2, 30, 0)).slot2D(13, 5).val()
            wall = cq.Face.makeFromWires(wall.outerWire(), [hole])
        panels.append(wall)
        low, high = (4, 56) if i==0 else (0, 60)
        scores.append(((x, low), (x, high)))
        for y0, y1, score in ((-20, 0, 0), (60, 77.25, 60))[:ends]:
            panels.append(rectangle(x+2, y0, x+width-2, y1))
            scores.append(((x+2, score), (x+width-2, score)))
        x += width
    stock = panels[0].fuse(*panels[1:]).clean().Faces()[0]
    return stock, scores, panels


class NativeCompensationTest(TestCase):
    def test_review_rounds_only_a_measured_terminal_setback(self):
        form = dict(datum="inner",dimensions_mm=[90,40,60])
        spec = dict(_production_profile=None,_production_material=None,production_input=form)
        shape,scores,panels = invented_blank(2,(91,41,91,38.5))
        adjusted,plan = reshape_native(shape,scores,panels,[],spec,"FEFCO 0201",2.4)
        face,hinges = adjusted[0]
        record = plan["tail_rounding"]
        self.assertEqual((record["model_tail_mm"],record["drawn_tail_mm"]),(38.5,39))
        self.assertEqual(plan["status"],"review")
        self.assertEqual(len(face.innerWires()),1)
        self.assertAlmostEqual(face.BoundingBox().xlen-shape.BoundingBox().xlen,.5)
        original_vertical = sorted(a[0] for a,b in scores if a[0]==b[0])
        self.assertEqual(sorted(a[0] for a,b in hinges if a[0]==b[0]),original_vertical)
        for tail,kind in ((41,"0201"),(38.25,"0201"),(40.5,"0203")):
            unchanged,folds,pieces=invented_blank(2,(91,41,91,tail))
            with self.assertRaisesRegex(ValueError,"缺少本机"):
                reshape_native(unchanged,folds,pieces,[],spec,"FEFCO "+kind,2.4)

    def test_existing_throats_and_holes_override_local_slot(self):
        stock,scores,_ = invented_blank(2)
        spec = dict(_default_slot_mm=8.25,process={"slot_mm":9})
        cut,adjusted,info = native_slots(stock,scores,spec,"FEFCO 0201")
        self.assertEqual((info["slot_source"],info["slot_count"],info["slot_mm"]),("model_flat",6,4))
        self.assertTrue(info["machine_hold_reasons"])
        self.assertEqual(len(cut.innerWires()),1)
        self.assertAlmostEqual(cut.Area(),stock.Area())
        self.assertEqual(adjusted,scores)

    def test_butting_flaps_need_real_hinges_and_a_clear_cut_to_the_edge(self):
        stock=rectangle(0,0,100,47)
        scores=[((10,10),(10,37)),((55,10),(55,37)),((10,10),(55,10)),
                ((55,10),(100,10)),((10,37),(55,37)),((55,37),(100,37))]
        spec=dict(_default_slot_mm=8.25)
        cut,adjusted,info=native_slots(stock,scores,spec,"FEFCO 0201")
        self.assertEqual((info["slot_count"],info["slot_source"]),(2,"local_default"))
        self.assertAlmostEqual(stock.Area()-cut.Area(),2*10*8.25)
        self.assertAlmostEqual(adjusted[3][0][0]-adjusted[2][1][0],8.25)
        for family in ("套装","围框"):
            keep,_,res=native_slots(stock,scores,spec,family)
            self.assertAlmostEqual(keep.Area(),stock.Area())
            self.assertEqual(res["slot_source"],"review")
        keep,_,res=native_slots(stock,scores,spec,"FEFCO 0201",verified=True)
        self.assertAlmostEqual(keep.Area(),stock.Area())
        self.assertFalse(res.get("added_flap_slots"))
        keep,_,res=native_slots(stock,scores[:2],spec,"围框")
        self.assertEqual(res,{})
        hole=cq.Workplane("XY",origin=(55,4,0)).circle(2).val()
        with_hole=cq.Face.makeFromWires(stock.outerWire(),[hole])
        keep,_,res=native_slots(with_hole,scores,spec,"FEFCO 0201")
        self.assertEqual(len(keep.innerWires()),1)
        self.assertEqual(res["slot_count"],1)
        self.assertEqual(res["unresolved_slot_locations"],1)

    def test_split_has_two_left_tabs_and_only_real_hole(self):
        shape, scores, panels = invented_blank(2)
        profile = invented_profile()
        profile["sheet_limit_mm"] = [200, 160]
        spec = dict(_production_profile=profile, _production_material="Q-test",
                    production_input=dict(datum="inner", dimensions_mm=[90, 40, 60]))
        pieces, plan = reshape_native(shape, scores, panels, [], spec, "FEFCO 0201", 2.4)
        self.assertEqual(plan["flap_basis"],"measured")
        self.assertEqual([len(face.innerWires()) for face, _ in pieces], [1, 0])
        for (face, scores), expected in zip(pieces, plan["pieces"], strict=True):
            vertical = sorted(a[0] for a,b in scores if a[0]==b[0])
            box = face.BoundingBox()
            self.assertEqual(len(scores), 6)
            self.assertAlmostEqual(vertical[0], plan["seam_mm"])
            self.assertAlmostEqual(vertical[1]-vertical[0], plan["production_mm"][0])
            self.assertAlmostEqual(box.xmax-vertical[1],plan["production_mm"][1]-plan["end_trim_mm"])
            self.assertAlmostEqual(box.xlen,expected["blank_size_mm"][0])
            self.assertAlmostEqual(box.ylen,expected["blank_size_mm"][1])
            flap_scores=sorted(set(a[1] for a,b in scores if a[1]==b[1]))
            self.assertAlmostEqual(flap_scores[0]-box.ymin,20)
            self.assertAlmostEqual(box.ymax-flap_scores[-1],17.25)
        hand_slot = pieces[0][0].innerWires()[0].BoundingBox()
        self.assertAlmostEqual(hand_slot.xlen, 13)
        self.assertAlmostEqual(hand_slot.ylen, 5)
        self.assertAlmostEqual((hand_slot.xmin+hand_slot.xmax)/2, plan["seam_mm"]+plan["production_mm"][0]/2)

    def test_single_end_uses_only_source_flaps(self):
        shape, scores, panels = invented_blank(1)
        spec = dict(_production_profile=invented_profile(), _production_material="Q-test",
                    production_input=dict(datum="inner", dimensions_mm=[90, 40, 60]))
        pieces, plan = reshape_native(shape, scores, panels, [], spec, "FEFCO 0200", 2.4)
        self.assertEqual(len(pieces),1)
        face, scores = pieces[0]
        self.assertEqual(len(scores),8)
        self.assertAlmostEqual(face.BoundingBox().ylen, plan["production_mm"][2]+plan["flap_mm"])

    def test_rigid_edge_slot_and_internal_circle(self):
        outer = cq.Workplane("XY").polyline([
            (0,0), (75,0), (75,38), (31,38), (31,29), (24,29), (24,38), (0,38)
        ]).close().val()
        hole = cq.Workplane("XY",origin=(12,16,0)).circle(2.25).val()
        shape = cq.Face.makeFromWires(outer,[hole])
        for width in (55,95):
            xmap = _axis_map(shape,"x",[(0,0),(75,width)],[])
            result = _moved_section(shape,xmap,lambda y:y,(0,75),(0,38))
            self.assertTrue(result.isValid())
            slot = sorted(v.Center().x for v in result.outerWire().Vertices() if abs(v.Center().y-29)<1e-6)
            self.assertAlmostEqual(slot[1]-slot[0],7)
            self.assertAlmostEqual(result.innerWires()[0].BoundingBox().xlen,4.5)
            self.assertAlmostEqual(result.BoundingBox().xlen, width)

    def test_stray_parallel_wall_cannot_supply_an_enclosure(self):
        def board(length, width, height, pos):
            return cq.Workplane("XY").box(length,width,height,centered=False).val().translate(pos)
        walls = [board(90,2,60,(0,0,0)),board(90,2,60,(0,40,0)),
                 board(2,42,60,(0,0,0)),board(2,42,60,(88,0,0))]
        self.assertEqual(_measure_enclosure(walls,check_mates=True), [86.,38.,60.])
        for displacement in ((0,150,0),(170,0,0),(0,0,63)):
            with self.assertRaises(ValueError):
                _measure_enclosure([*walls[:3],walls[-1].translate(displacement)],check_mates=True)


def single_end_step(work, upper):
    """Construct a small original four-wall carton with one physical flap per wall."""
    t, seam, h = 2.4, 15, 60
    widths = [91,41,91,41]
    starts = [seam+sum(widths[:i]) for i in range(4)]
    line = h if upper else 0
    def board(x,y,w,d):
        return cq.Solid.makeBox(w,d,t,(x,y,-t/2))
    pieces = {"Glue tab":board(0,4,seam,h-8)}
    def link(first, second, point, axis, length):
        cylinder = cq.Solid.makeCylinder(t/2,length,point,axis)
        pieces[first] = pieces[first].fuse(cylinder).clean()
        pieces[second] = pieces[second].cut(cylinder).clean()
    for i, (x,w) in enumerate(zip(starts,widths)):
        wall, flap = f"Wall {i}", f"Flap {i}"
        pieces[wall] = board(x,0,w,h)
        if i==0:
            cutter = cq.Workplane("XY").center(x+w/2, h/2).slot2D(13,5).extrude(t,both=True)
            pieces[wall] = pieces[wall].cut(cutter.val()).clean()
        pieces[flap] = board(x+2, h if upper else -18, w-4, 18)
        link("Glue tab" if i==0 else f"Wall {i-1}",wall,(x,6,0),(0,1,0),h-12)
        link(wall,flap,(x+4,line,0),(1,0,0),w-8)
    pivots = [(seam,0),(seam+widths[0],0),(seam+widths[0],widths[1]),(seam,widths[1])]
    def closed(name, shape):
        if name=="Glue tab":
            return shape.rotate((seam,0,0),(seam,1,0),90)
        label, number = name.split()
        n = int(number)
        if label=="Flap":
            shape = shape.rotate((0,line,0),(1,line,0),90 if upper else -90)
        x,z = pivots[n]
        return shape.translate((-starts[n],0,0)).rotate((0,0,0),(0,1,0),-90*n).translate((x,0,z))
    for label in ("Closed","Plano"):
        assembly = cq.Assembly(name=label)
        for name, shape in pieces.items():
            assembly.add(closed(name,shape) if label=="Closed" else shape,name=name)
        cq.Assembly(name="FEFCO 0200 B-flute").add(assembly).export(str(work/f"{label}.step"))


class NativeDrawingTest(TestCase):
    def test_model_flat_slot_gets_one_dimension_with_an_unmapped_named_grade(self):
        from auto_job import auto_draw
        from draw import build
        with TemporaryDirectory() as tmp, patch.dict(os.environ,PACKAGING_CAD_CONFIG_DIR=tmp):
            work=Path(tmp)
            single_end_step(work,True)
            (work/"production-profile.json").write_text(json.dumps(invented_profile()),encoding="utf8")
            result=auto_draw(Namespace(source=work/"Closed.step",flat=work/"Plano.step",output=work/"auto.dxf",acad=None,oda=None))
            jobfile=Path(result["job"])
            job=json.loads(jobfile.read_bytes())
            next(p for p in job["parts"] if p["method"]=="native_carton")["auto_feature_dimensions"]=False
            jobfile.write_text(json.dumps(job),encoding="utf8")
            out=work/"review.dxf"
            review=build(Namespace(step=Path(result["step"]),job=jobfile,output=out,acad=None,oda=None,machine_paths=None))
            part,=review["production_parts"]
            self.assertEqual(part["production_status"],"review")
            self.assertIn("已有材料描述",part["production_reason"])
            self.assertEqual(part["slot_source"],"model_flat")
            dims=ezdxf.readfile(out).modelspace().query("DIMENSION")
            self.assertEqual(sum(abs(d.get_measurement()-part["slot_mm"])<1e-6 for d in dims),1)

    def test_automatic_split_single_end_dimensions_and_redelivery(self):
        from auto_job import auto_draw
        from draw import verify_delivery
        for upper in (False,True):
            with self.subTest(upper=upper), TemporaryDirectory() as tmp, patch.dict(os.environ,PACKAGING_CAD_CONFIG_DIR=tmp):
                work = Path(tmp)
                single_end_step(work,upper)
                profile = invented_profile()
                profile["sheet_limit_mm"] = [195,150]
                profile["materials"]["Q-test"]["aliases"] = ["B-flute","B楞瓦楞纸板"]
                (work/"production-profile.json").write_text(json.dumps(profile),encoding="utf8")
                result = auto_draw(Namespace(source=work/"Closed.step",flat=work/"Plano.step",
                                             output=work/"split.dxf",acad=None,oda=None))
                self.assertTrue(verify_delivery(*[Path(result[k]) for k in ("step","job","drawing")])["verified"])
                report = json.loads(Path(result["report"]).read_bytes())
                parts = report["geometry"]["parts"]
                sheets = {s["id"]:s for s in report["drawing"]["sheets"]}
                doc = ezdxf.readfile(result["drawing"])
                self.assertEqual(result["production_status"],"ready_dimensions")
                self.assertEqual(len(parts),2)
                self.assertEqual(parts[0]["source_job_id"],parts[1]["source_job_id"])
                self.assertEqual(sorted(p["holes"] for p in parts),[0,1])
                for part in parts:
                    sheet = sheets[part["id"]]
                    self.assertEqual(part["quantity"],1)
                    self.assertEqual(part["hinges"],4)
                    self.assertEqual(len(sheet["cut_openings"]),part["holes"])
                    self.assertFalse(sheet["dimension_line_collisions"])
                    self.assertFalse(sheet["dimension_text_collisions"])
                    self.assertFalse(sheet["node_check"]["cut_nodes_with_degree_other_than_two"])
                    cut = part["layers"]["CUT"]
                    size = bbox.extents(doc.modelspace().query(f'*[layer=="{cut}"]')).size
                    body = part["production_mm"][2]
                    flap = size.y-body
                    for reference in (size.x,size.y,body,flap):
                        self.assertTrue(any(abs(value-reference)<1e-5 for value in sheet["dimension_values_mm"]),
                                        (reference,sheet["dimension_values_mm"]))
