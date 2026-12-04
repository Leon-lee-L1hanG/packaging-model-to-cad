import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


ENTRY = Path(__file__).resolve().parents[1] / "scripts/runtime.py"
sys.path.insert(0, str(ENTRY.parent))
import runtime


class RuntimeTest(unittest.TestCase):
    def test_status_on_plain_python_has_no_install_side_effects(self):
        with TemporaryDirectory() as folder:
            runtime = Path(folder) / "runtime"
            env = dict(os.environ, PACKAGING_CAD_RUNTIME_DIR=str(runtime), PIP_NO_INDEX="1")
            proc = subprocess.run([sys.executable, "-S", "-X", "utf8", str(ENTRY), "status"],
                                  env=env, capture_output=True, check=True)
            status = json.loads(proc.stdout)
            self.assertFalse(status["cad_packages_detected"])
            self.assertIn("STEP", status["inputs_after_setup"])
            self.assertIn("DXF", status["outputs_after_setup"])
            self.assertEqual([], list(Path(folder).iterdir()))

    def test_empty_offline_source_never_starts_pip(self):
        with TemporaryDirectory() as folder:
            runtime = Path(folder) / "runtime"
            env = dict(os.environ, PACKAGING_CAD_RUNTIME_DIR=str(runtime), PIP_NO_INDEX="1")
            proc = subprocess.run([sys.executable, "-S", "-X", "utf8", str(ENTRY), "ensure",
                                   "--wheelhouse", str(Path(folder)/"missing")], env=env, capture_output=True)
            self.assertNotEqual(0, proc.returncode)
            self.assertIn("离线依赖目录", proc.stderr.decode("utf8"))
            self.assertFalse(runtime.exists())

    def test_adopt_legacy_wizard_environment_without_install(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"LOCALAPPDATA":folder, "XDG_DATA_HOME":folder}):
            os.environ.pop("PACKAGING_CAD_RUNTIME_DIR", None)
            expected = Path(folder)/"packaging-model-to-cad"/f"runtime-py{sys.version_info.major}{sys.version_info.minor}"
            self.assertEqual(expected, runtime.runtime_dir())
            python = runtime.venv_python(expected)
            python.parent.mkdir(parents=True)
            python.touch()
            (expected/"pyvenv.cfg").touch()
            with (patch.object(runtime, "current_has_packages", return_value=False),
                  patch.object(runtime, "compatible_packages", return_value=True),
                  patch.object(runtime.subprocess, "run", return_value=subprocess.CompletedProcess([],0)) as run):
                self.assertEqual(python, runtime.ensure(Path(folder)/"unavailable-wheels"))
                run.assert_called_once()
                command = run.call_args.args[0]
                self.assertIn("import cadquery", command[-1])
                self.assertNotIn("pip", command)

    def test_marked_cache_with_broken_import_cannot_be_reported_ready(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"PACKAGING_CAD_RUNTIME_DIR":folder}):
            directory = Path(folder)
            python = runtime.venv_python(directory)
            python.parent.mkdir(parents=True)
            python.touch()
            (directory/"pyvenv.cfg").touch()
            marker = directory/".packaging-cad-ready"
            marker.write_bytes(runtime.REQUIREMENTS.read_bytes())
            with (patch.object(runtime, "current_has_packages", return_value=False),
                  patch.object(runtime, "compatible_packages", return_value=True),
                  patch.object(runtime.subprocess, "run", return_value=subprocess.CompletedProcess([],1))):
                with self.assertRaisesRegex(ValueError, "离线依赖目录"):
                    runtime.ensure(directory/"missing-wheels")
                self.assertFalse(marker.exists())
