from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class StepInputTest(unittest.TestCase):
    def test_rejected_attachments_need_no_cad_dependencies(self):
        ole_header = bytes.fromhex("D0CF11E0A1B11AE1")
        with TemporaryDirectory() as directory:
            work = Path(directory)
            for filename, message in [("包装.ICS", "在 CAXA 3D 中打开并导出 STEP"),
                                      ("包装.STP", "请用原建模软件打开并导出 STEP")]:
                model = work / filename
                model.write_bytes(ole_header)
                for args in [
                    ["draw.py", "inspect", model, "--output", work / "inventory.json"],
                    ["draw.py", "build", model, work / "missing.json", work / "output.dxf"],
                    ["doubao_step.py", model, work / "missing.json", work / "output"],
                ]:
                    with self.subTest(model=filename, command=args[:2]):
                        result = subprocess.run(
                            [sys.executable, "-S", "-X", "utf8", SCRIPTS / args[0], *args[1:]],
                            cwd=work, capture_output=True, text=True, encoding="utf8")
                        self.assertNotEqual(0, result.returncode)
                        self.assertIn(message, result.stderr)
                        self.assertNotIn("Traceback", result.stderr)
                        self.assertEqual([model], list(work.iterdir()))
                model.unlink()


if __name__ == "__main__":
    unittest.main()
