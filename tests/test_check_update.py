from contextlib import ExitStack
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import check_update as updates


class UpdateChecks(unittest.TestCase):
    def setUp(self):
        cleanups = ExitStack()
        self.addCleanup(cleanups.close)
        self.folder = Path(cleanups.enter_context(TemporaryDirectory()))
        self.version = self.folder / "VERSION"
        self.version.write_text("1.0.20-rc.1", encoding="ascii")
        cleanups.enter_context(patch.object(updates, "VERSION_FILE", self.version))
        cleanups.enter_context(patch.object(updates, "cache_path", return_value=self.folder / "cache.json"))
        self.get = cleanups.enter_context(patch.object(updates, "urlopen"))

    def release(self, tag, draft=False, prerelease=False):
        self.get.return_value = BytesIO(json.dumps(dict(tag_name=tag, draft=draft, prerelease=prerelease)).encode())

    def test_stable_candidate_upgrade_and_checked_endpoint(self):
        self.release("v1.0.20")
        info = updates.check_update()
        self.assertEqual(info["status"], "update_available")
        self.assertEqual(info["url"], updates.RELEASE_PAGE + "/tag/v1.0.20")
        req, = self.get.call_args.args
        self.assertEqual((req.full_url, req.get_method(), req.data), (updates.LATEST, "GET", None))
        self.assertIsNone(req.get_header("Authorization"))
        self.assertEqual(info, updates.check_update())
        self.assertEqual(self.get.call_count, 1)

    def test_numeric_versions_same_older_and_new_major(self):
        self.version.write_text("1.10.2+local.1", encoding="ascii")
        for tag, expected in [("v1.9.18","no_update"), ("v1.10.2","no_update"), ("v2.0.0","update_available")]:
            with self.subTest(tag=tag):
                self.release(tag)
                self.assertEqual(updates.check_update(refresh=True)["status"], expected)

    def test_expired_cache_checks_the_new_release(self):
        self.release("v1.0.19")
        with patch.object(updates.time, "time", return_value=1000):
            self.assertEqual(updates.check_update()["status"], "no_update")
        self.release("v1.0.20")
        with patch.object(updates.time, "time", return_value=1601):
            self.assertEqual(updates.check_update()["status"], "update_available")

    def test_drafts_prereleases_unrecognized_tags_and_network_failure(self):
        for args in (("v2.0.0",True), ("v2.0.0",False,True), ("v2.0.0-beta.1",), ("bad",)):
            with self.subTest(args=args):
                self.release(*args)
                self.assertEqual(updates.check_update(refresh=True)["status"], "unavailable")
        self.get.side_effect = TimeoutError()
        self.assertEqual(updates.check_update(refresh=True)["status"], "unavailable")
        self.get.reset_mock()
        self.assertEqual(updates.check_update()["status"], "unavailable")
        self.get.assert_not_called()

    def test_rate_limit_falls_back_to_this_repository_release_page(self):
        redirected = MagicMock()
        redirected.__enter__.return_value.geturl.return_value = updates.RELEASE_PAGE + "/tag/v2.0.0"
        limited = HTTPError(updates.LATEST, 403, "rate limit", {}, None)
        self.get.side_effect = [limited, redirected]
        self.assertEqual(updates.check_update(refresh=True)["status"], "update_available")
        second_request = self.get.call_args.args[0]
        self.assertEqual((second_request.full_url, second_request.method), (updates.RELEASE_PAGE+"/latest","HEAD"))
        redirected.__enter__.return_value.geturl.return_value = "https://example.com/releases/tag/v3.0.0"
        self.get.side_effect = [limited, redirected]
        self.assertEqual(updates.check_update(refresh=True)["status"], "unavailable")

    def test_direct_command_preserves_stdout_and_shows_new_release(self):
        cache = self.folder / "packaging-model-to-cad/cache/github-release.json"
        updates.save_cache(cache, "v999.0.0")
        env = dict(os.environ, XDG_CACHE_HOME=str(self.folder), LOCALAPPDATA=str(self.folder),
                   PACKAGING_CAD_CONFIG_DIR=str(self.folder), PYTHONUTF8="1")
        run = subprocess.run([sys.executable, "-S", str(SCRIPTS/"draw.py"), "title-profile"],
                             env=env, capture_output=True, encoding="utf8", check=True)
        self.assertEqual(json.loads(run.stdout)["title_values"], {})
        self.assertIn("v999.0.0", run.stderr)


if __name__ == "__main__":
    unittest.main()
