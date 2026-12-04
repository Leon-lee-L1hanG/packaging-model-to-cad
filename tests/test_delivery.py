from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import ezdxf


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from draw import verify_delivery


class DeliveryTest(unittest.TestCase):
    def test_resending_a_native_flat_checks_both_manufacturing_sources(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            jobdir = root / "原作业"
            jobdir.mkdir()
            step, cad = root/"scene.step", root/"issued.dxf"
            flat, die, job = jobdir/"flat.step", jobdir/"flat.dxf", jobdir/"sheet.json"
            step.write_bytes(b"original input")
            cad.write_bytes(b"issued drawing")
            flat.write_bytes(b"developed model")
            die.write_bytes(b"approved dieline")
            def sha(file):
                return hashlib.sha256(file.read_bytes()).hexdigest()
            process = dict(flat_step=flat.name,flat_step_sha256=sha(flat),
                           dieline_dxf=die.name,dieline_dxf_sha256=sha(die),confirmed=True)
            job.write_text(json.dumps({"parts":[dict(id="C",method="native_carton",process=process)]}),encoding="utf8")
            entry = dict(id="C",method="native_carton",template_confirmed=True,flat_step_sha256=sha(flat),dieline_dxf_sha256=sha(die))
            report = dict(geometry=dict(step_sha256=sha(step),parts=[entry]),dwg_readback=None,
                          job_sha256=sha(job),drawing_sha256=sha(cad))
            cad.with_suffix(".dxf.json").write_text(json.dumps(report),encoding="utf8")
            self.assertTrue(verify_delivery(step,job,cad)["verified"])
            for file, key in ((flat,"flat_step"),(die,"dieline_dxf")):
                original=file.read_bytes()
                file.write_bytes(original+b"new revision")
                with self.assertRaisesRegex(ValueError,key):
                    verify_delivery(step,job,cad)
                file.write_bytes(original)

    def test_summary_identifies_pending_parts_after_partial_delivery(self):
        source = ROOT / "examples/fixture.step"
        job = json.loads((ROOT / "examples/job.json").read_bytes())
        job["parts"] = [job["parts"][0],
                        {"id":"CHECK","name":"待辨认","role":"unknown","solid_indices":[2]},
                        {"id":"UNVERIFIED","name":"零件","role":"packaging","solid_indices":[3],"method":"views"},
                        {"id":"EXCLUDE","name":"产品","role":"product","solid_indices":[5]}]
        with TemporaryDirectory() as folder:
            work = Path(folder)
            env = dict(os.environ,PACKAGING_CAD_CONFIG_DIR=str(work/"settings"))
            jobfile = work / "job.json"
            jobfile.write_text(json.dumps(job),encoding="utf8")
            out = subprocess.check_output([sys.executable,"-X","utf8", ROOT / "scripts/doubao_step.py",
                                          source, jobfile, work],env=env,timeout=60)
            result = json.loads(out)
            self.assertEqual(result["sheets"],1)
            self.assertEqual({(r["id"],r["reason"]) for r in result["unresolved_parts"]},
                             {("CHECK","unknown"),("UNVERIFIED","selection_unverified")})

    def test_concurrent_revisions_bind_each_job_and_keep_the_previous_drawing(self):
        step = ROOT / "examples/fixture.step"
        template = (ROOT / "examples/job.json").read_text(encoding="utf8")
        with TemporaryDirectory() as folder:
            work = Path(folder)
            env = dict(os.environ, PACKAGING_CAD_CONFIG_DIR=str(work / "settings"))
            original = work / "fixture_打样图.dxf"
            original.write_bytes(b"previous user drawing")
            orphan_report = work / "fixture_打样图_v2.dxf.json"
            orphan_report.write_bytes(b"existing report without drawing")
            jobs = []
            for index in (1, 2):
                job = json.loads(template)
                job["title_values"] = {"制图人": f"绘图员{index}"}
                path = work / f"job-{index}.json"
                path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8-sig")
                jobs.append(path)

            def run_job(path):
                output = subprocess.check_output(
                    [sys.executable, "-X", "utf8", ROOT / "scripts/doubao_step.py", step, path, work],
                    env=env, timeout=120)
                return json.loads(output)

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(run_job, jobs))
            drawings = [Path(item["drawing"]) for item in results]
            self.assertEqual({p.name for p in drawings}, {"fixture_打样图_v3.dxf", "fixture_打样图_v4.dxf"})
            self.assertEqual(original.read_bytes(), b"previous user drawing")
            self.assertEqual(orphan_report.read_bytes(), b"existing report without drawing")
            self.assertFalse(orphan_report.with_suffix("").exists())
            for job, result, drawing in zip(jobs, results, drawings):
                with self.subTest(job=job):
                    report = json.loads(Path(result["report"]).read_bytes())
                    self.assertEqual(report["job_sha256"], hashlib.sha256(job.read_bytes()).hexdigest())
                    title = json.loads(job.read_text(encoding="utf-8-sig"))["title_values"]["制图人"]
                    layout = ezdxf.readfile(drawing).layouts.get("图纸01")
                    self.assertIn(title, [e.plain_text() for e in layout.query("TEXT MTEXT")])
                    verified = subprocess.check_output([sys.executable, "-S", "-X", "utf8",
                        ROOT / "scripts/draw.py", "verify-delivery", step, job, drawing])
                    self.assertTrue(json.loads(verified)["verified"])
            with self.assertRaisesRegex(ValueError, "作业单"):
                verify_delivery(step, jobs[1], drawings[0])
            renamed = drawings[0].with_suffix(".dwg")
            renamed.write_bytes(drawings[0].read_bytes())
            renamed.with_suffix(".dwg.json").write_bytes(Path(results[0]["report"]).read_bytes())
            with self.assertRaisesRegex(ValueError, "交付格式"):
                verify_delivery(step, jobs[0], renamed)
            changed = work / "other.step"
            changed.write_bytes(step.read_bytes() + b"\n")
            with self.assertRaisesRegex(ValueError, "STEP 模型"):
                verify_delivery(changed, jobs[0], drawings[0])
            drawings[0].write_bytes(drawings[0].read_bytes() + b"\n")
            with self.assertRaisesRegex(ValueError, "成品 CAD"):
                verify_delivery(step, jobs[0], drawings[0])
            old_report = Path(results[1]["report"])
            info = json.loads(old_report.read_bytes())
            del info["job_sha256"]
            old_report.write_text(json.dumps(info), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "没有作业单哈希"):
                verify_delivery(step, jobs[1], drawings[1])

    def test_prepare_rejects_misnamed_ole_before_creating_a_work_directory(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "旧图.step"
            source.write_bytes(bytes.fromhex("D0CF11E0A1B11AE1"))
            work = root / "work"
            run = subprocess.run([sys.executable, "-S", "-X", "utf8", ROOT / "scripts/draw.py",
                                  "prepare-attachment", source, work], capture_output=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("OLE 复合文档", run.stderr.decode("utf8"))
            self.assertFalse(work.exists())
