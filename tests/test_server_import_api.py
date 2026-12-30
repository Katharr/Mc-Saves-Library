from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from test_save_importer import make_minimal_world, setup_project_skeleton


def http_json(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


class TestServerImportApi(unittest.TestCase):
    def _start_test_server(self, root: Path, import_manager):
        from server import create_server

        srv = create_server(root, port=0, import_manager=import_manager)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        return srv, t, f"http://127.0.0.1:{port}"

    def test_scan_endpoint_returns_candidates_and_rejects_missing_path(self):
        from save_importer import ImportJobManager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root)
            world = make_minimal_world(Path(tmp) / "incoming" / "Sky", level_name="Sky", mc_version="1.21.8")
            mgr = ImportJobManager(root)
            srv, _t, base = self._start_test_server(root, mgr)
            try:
                st, body = http_json(f"{base}/api/import/scan", "POST", {"path": str(world)})
                self.assertEqual(st, 200)
                self.assertTrue(body["ok"])
                self.assertEqual(len(body["candidates"]), 1)
                self.assertEqual(body["candidates"][0]["level_name"], "Sky")

                st2, body2 = http_json(f"{base}/api/import/scan", "POST", {"path": str(Path(tmp) / "missing")})
                self.assertEqual(st2, 400)
                self.assertIn("error", body2)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_start_status_and_409_busy_conflict(self):
        from save_importer import ImportJobManager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root)
            world = make_minimal_world(Path(tmp) / "incoming" / "Camp", level_name="Camp", mc_version="1.21.8")
            gate = threading.Event()

            def gated_render(info, unmined_exe, assets_dir, maps_dir, enable_web_map=True):
                gate.wait(timeout=3.0)
                return [], [], {}

            mgr = ImportJobManager(
                root,
                map_renderer_fn=gated_render,
                icon_extractor_fn=lambda *a, **kw: {"available": []},
                unmined_finder_fn=lambda _: Path("unmined-cli.exe"),
            )
            srv, _t, base = self._start_test_server(root, mgr)
            try:
                st, body = http_json(
                    f"{base}/api/import/start",
                    "POST",
                    {"items": [{"source_path": str(world), "target_name": "01_1.21.8_Camp"}]},
                )
                self.assertEqual(st, 202)
                self.assertTrue(body["ok"])
                self.assertEqual(body["job"]["status"], "running")

                st_busy, body_busy = http_json(
                    f"{base}/api/import/start",
                    "POST",
                    {"items": [{"source_path": str(world), "target_name": "02_1.21.8_Camp"}]},
                )
                self.assertEqual(st_busy, 409)
                self.assertIn("error", body_busy)

                gate.set()
                deadline = time.time() + 5.0
                final = None
                while time.time() < deadline:
                    st_p, body_p = http_json(f"{base}/api/import/status")
                    self.assertEqual(st_p, 200)
                    if body_p["job"] and body_p["job"]["status"] != "running":
                        final = body_p["job"]
                        break
                    time.sleep(0.05)
                self.assertIsNotNone(final)
                self.assertEqual(final["status"], "completed")
            finally:
                gate.set()
                srv.shutdown()
                srv.server_close()

    def test_overrides_binding_alias_updates_player_roster_in_data_json(self):
        from save_importer import ImportJobManager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root)
            mgr = ImportJobManager(root)
            srv, _t, base = self._start_test_server(root, mgr)
            try:
                st, body = http_json(
                    f"{base}/api/overrides",
                    "POST",
                    {
                        "uuid_aliases": {"12345678-1234-1234-1234-1234567890ab": "NewFriend"},
                        "saves": {},
                    },
                )
                self.assertEqual(st, 200)
                self.assertTrue(body["ok"])
                self.assertIn("NewFriend", body["data"]["player_roster"])
                saved = json.loads((root / "dist" / "data.json").read_text(encoding="utf-8"))
                self.assertIn("NewFriend", saved["player_roster"])
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
