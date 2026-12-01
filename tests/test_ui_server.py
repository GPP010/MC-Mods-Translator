from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mc_migrator.ui import create_ui_server


FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "sample-fabric-mod"


class TestLocalUIServer(unittest.TestCase):
    def setUp(self) -> None:
        self.server = create_ui_server(host="127.0.0.1", port=0)
        port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def _get(self, path: str) -> tuple[int, str]:
        with urllib.request.urlopen(f"{self.base_url}{path}", timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")

    def _post(self, path: str, payload: dict) -> tuple[int, dict]:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_index_html_served_locally_without_cdn(self) -> None:
        status, html = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("MC-Mods-Translator", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("http://", html)

    def test_versions_and_health(self) -> None:
        status, health_raw = self._get("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(health_raw)["ok"])

        status, vers_raw = self._get("/api/versions")
        self.assertEqual(status, 200)
        vers = json.loads(vers_raw)
        self.assertEqual(vers["default_version"], "26.3")
        mc_list = [v["minecraft_version"] for v in vers["versions"]]
        self.assertIn("1.20.2", mc_list)
        self.assertIn("26.3", mc_list)

    def test_fs_list_and_inspect_and_dry_run_migrate(self) -> None:
        status, fs_data = self._post("/api/fs/list", {"path": str(REPO_ROOT / "tests" / "fixtures")})
        self.assertEqual(status, 200)
        names = {e["name"]: e["is_fabric_mod"] for e in fs_data["entries"]}
        self.assertTrue(names.get("sample-fabric-mod"))

        status, insp = self._post(
            "/api/inspect",
            {"mod_dir": str(FIXTURE_DIR), "target_version": "1.21.4"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(insp["mod_id"], "samplemod")
        self.assertEqual(insp["target"]["minecraft_version"], "1.21.4")
        self.assertEqual(insp["target"]["java_version"], 21)

        status, mig = self._post(
            "/api/migrate",
            {
                "mod_dir": str(FIXTURE_DIR),
                "target_version": "26.3",
                "dry_run": True,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(mig["dry_run"])
        self.assertGreaterEqual(len(mig["phase1_changes"]), 4)
        self.assertGreaterEqual(len(mig["phase2_changes"]), 2)
        self.assertIn("Reporte de Migración", mig["report_markdown"])


if __name__ == "__main__":
    unittest.main()
