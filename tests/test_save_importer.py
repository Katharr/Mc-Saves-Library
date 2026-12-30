from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import nbtlib
from nbtlib.tag import Byte, Compound, Int, Long, String

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))


def make_minimal_world(
    world_dir: Path,
    *,
    level_name: str = "MyWorld",
    mc_version: str = "1.21.8",
    game_type: int = 0,
    seed: int = 123456789,
    time_ticks: int = 72000,
    last_played_ms: int = 1750000000000,
    hardcore: int = 0,
) -> Path:
    world_dir.mkdir(parents=True, exist_ok=True)
    data = Compound({
        "LevelName": String(level_name),
        "DataVersion": Int(4440),
        "Version": Compound({"Name": String(mc_version)}),
        "GameType": Int(game_type),
        "hardcore": Byte(hardcore),
        "WorldGenSettings": Compound({"seed": Long(seed)}),
        "Time": Long(time_ticks),
        "LastPlayed": Long(last_played_ms),
        "SpawnX": Int(0),
        "SpawnY": Int(64),
        "SpawnZ": Int(0),
    })
    root = nbtlib.File({"Data": data})
    root.save(world_dir / "level.dat")
    (world_dir / "region").mkdir(exist_ok=True)
    (world_dir / "region" / "r.0.0.mca").write_bytes(b"mock-region-data")
    return world_dir


def setup_project_skeleton(root: Path, *, real_names: list[str] | None = None, existing_saves: list[dict] | None = None) -> None:
    (root / "saves").mkdir(parents=True, exist_ok=True)
    (root / "dist").mkdir(parents=True, exist_ok=True)
    (root / "web").mkdir(parents=True, exist_ok=True)
    (root / "cache").mkdir(parents=True, exist_ok=True)
    cfg = {
        "saves_dir": "saves",
        "demo_saves": [],
        "offline_name_hints": [],
        "real_player_names": real_names if real_names is not None else ["PlayerA", "PlayerB", "PlayerC"],
        "uuid_aliases": {},
    }
    (root / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    (root / "user_overrides.json").write_text(json.dumps({"uuid_aliases": {}, "saves": {}}, ensure_ascii=False, indent=2), encoding="utf-8")
    (root / "web" / "template.html").write_text(
        "<!doctype html><html><body><script>window.__DATA__ = /*__DATA_PLACEHOLDER__*/null;</script></body></html>",
        encoding="utf-8",
    )
    payload = {
        "mode": "all",
        "generated_at": "2026-12-30 23:00",
        "saves_dir": str(root / "saves"),
        "icons": [],
        "saves": existing_saves or [],
    }
    (root / "dist" / "data.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class TestPlayerRosterAndScan(unittest.TestCase):
    def test_build_player_roster_merges_and_dedupes_case_insensitively(self):
        from save_importer import build_player_roster

        config = {
            "real_player_names": ["PlayerA", "PlayerB", "PlayerC"],
            "uuid_aliases": {"11111111-1111-1111-1111-111111111111": "Alice"},
        }
        overrides = {
            "uuid_aliases": {
                "22222222-2222-2222-2222-222222222222": "playera",
                "33333333-3333-3333-3333-333333333333": " NewFriend ",
                "44444444-4444-4444-4444-444444444444": "",
            }
        }
        roster = build_player_roster(config, overrides)
        self.assertEqual(roster, ["PlayerA", "PlayerB", "PlayerC", "Alice", "NewFriend"])

    def test_scan_single_world_generates_numbered_sanitized_name(self):
        from save_importer import scan_import_candidates

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root)
            (root / "saves" / "09_1.21.8_existing").mkdir()

            src = make_minimal_world(
                Path(tmp) / "incoming" / "BadNameWorld",
                level_name="Bad:Name*World?",
                mc_version="1.21.10",
                seed=999,
                time_ticks=144000,
            )

            candidates = scan_import_candidates(src, root)
            self.assertEqual(len(candidates), 1)
            c = candidates[0]
            self.assertEqual(c["level_name"], "Bad:Name*World?")
            self.assertEqual(c["mc_version"], "1.21.10")
            self.assertEqual(c["playtime_hours"], 2.0)
            self.assertEqual(c["seed"], "999")
            self.assertFalse(c["is_duplicate"])
            self.assertTrue(c["suggested_name"].startswith("10_1.21.10_"))
            for bad in '<>:"/\\|?*':
                self.assertNotIn(bad, c["suggested_name"])

    def test_scan_parent_directory_finds_multiple_worlds_and_skips_nested(self):
        from save_importer import scan_import_candidates

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root)
            parent = Path(tmp) / "mc_saves"
            w1 = make_minimal_world(parent / "Alpha", level_name="Alpha", mc_version="1.21.8", seed=111, time_ticks=72000)
            # Nested fake world inside Alpha must NOT be discovered separately
            make_minimal_world(w1 / "nested_backup", level_name="Nested", mc_version="1.21.8", seed=222, time_ticks=72000)
            make_minimal_world(parent / "Beta", level_name="Beta", mc_version="1.21.9", seed=333, time_ticks=216000)

            candidates = scan_import_candidates(parent, root)
            names = [c["level_name"] for c in candidates]
            self.assertEqual(names, ["Alpha", "Beta"])
            self.assertTrue(candidates[0]["suggested_name"].startswith("01_1.21.8_"))
            self.assertTrue(candidates[1]["suggested_name"].startswith("02_1.21.9_"))

    def test_scan_marks_suspected_duplicate_cold_backup(self):
        from save_importer import scan_import_candidates

        existing = [
            {
                "id": "04_1.21.8_old",
                "level_name": "MainSMP",
                "seed": "424242",
                "playtime_hours": 10.0,
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root, existing_saves=existing)
            src = make_minimal_world(
                Path(tmp) / "incoming" / "MainSMP_copy",
                level_name="MainSMP",
                mc_version="1.21.8",
                seed=424242,
                time_ticks=720000,  # 10.0h
            )
            candidates = scan_import_candidates(src, root)
            self.assertEqual(len(candidates), 1)
            self.assertTrue(candidates[0]["is_duplicate"])
            self.assertEqual(candidates[0]["duplicate_of"], "04_1.21.8_old")

    def test_scan_avoids_existing_target_dir_collision(self):
        from save_importer import scan_import_candidates

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root)
            (root / "saves" / "05_1.21.8_Town").mkdir()
            # Existing dir with same target name if index matches
            src = make_minimal_world(Path(tmp) / "incoming" / "Town", level_name="Town", mc_version="1.21.8")
            # Force index collision check via helper as well
            from save_importer import resolve_unique_target_name

            unique = resolve_unique_target_name(root / "saves", "05_1.21.8_Town", set())
            self.assertNotEqual(unique, "05_1.21.8_Town")
            self.assertFalse((root / "saves" / unique).exists())

            candidates = scan_import_candidates(src, root)
            self.assertTrue(candidates[0]["suggested_name"].startswith("06_1.21.8_"))

    def test_scan_invalid_path_raises_value_error(self):
        from save_importer import scan_import_candidates

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root)
            with self.assertRaises(ValueError):
                scan_import_candidates(Path(tmp) / "does_not_exist", root)


class TestImportJobManager(unittest.TestCase):
    def _wait_job(self, mgr, timeout: float = 5.0) -> dict:
        import time

        deadline = time.time() + timeout
        while time.time() < deadline:
            job = mgr.get_status()
            if job and job["status"] != "running":
                return job
            time.sleep(0.05)
        self.fail("Import job did not finish within timeout")

    def test_batch_import_copies_keeps_source_and_merges_dist(self):
        from save_importer import ImportJobManager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root)
            s1 = make_minimal_world(Path(tmp) / "in" / "WorldA", level_name="WorldA", mc_version="1.21.8", seed=101)
            s2 = make_minimal_world(Path(tmp) / "in" / "WorldB", level_name="WorldB", mc_version="1.21.10", seed=202)
            rendered_calls = []

            def fake_render(info, unmined_exe, assets_dir, maps_dir, enable_web_map=True):
                rendered_calls.append((info["id"], enable_web_map))
                (maps_dir / info["id"]).mkdir(parents=True, exist_ok=True)
                (maps_dir / info["id"] / "index.html").write_text("map", encoding="utf-8")
                return [], [{"dim": "overworld", "label": "主世界", "rendered_regions": 1}], {}

            def fake_icons(project_root, item_ids, icons_dir, force=False):
                icons_dir.mkdir(parents=True, exist_ok=True)
                return {"available": ["minecraft:stone"]}

            mgr = ImportJobManager(
                root,
                map_renderer_fn=fake_render,
                icon_extractor_fn=fake_icons,
                unmined_finder_fn=lambda _: Path("unmined-cli.exe"),
            )
            mgr.start_job([
                {"source_path": str(s1), "target_name": "01_1.21.8_WorldA"},
                {"source_path": str(s2), "target_name": "02_1.21.10_WorldB"},
            ])
            job = self._wait_job(mgr)

            self.assertEqual(job["status"], "completed")
            self.assertTrue((s1 / "level.dat").is_file())
            self.assertTrue((s2 / "level.dat").is_file())
            self.assertTrue((root / "saves" / "01_1.21.8_WorldA" / "level.dat").is_file())
            self.assertTrue((root / "saves" / "02_1.21.10_WorldB" / "level.dat").is_file())
            self.assertEqual([c[1] for c in rendered_calls], [True, True])
            self.assertEqual([it["stage"] for it in job["items"]], ["done", "done"])

            data = json.loads((root / "dist" / "data.json").read_text(encoding="utf-8"))
            self.assertEqual([s["id"] for s in data["saves"]], ["02_1.21.10_WorldB", "01_1.21.8_WorldA"])
            for s in data["saves"]:
                self.assertIsInstance(s.get("imported_at_ms"), int)
                self.assertGreater(s["imported_at_ms"], 0)
            self.assertGreater(data["saves"][0]["imported_at_ms"], data["saves"][1]["imported_at_ms"])
            self.assertEqual(data["player_roster"], ["PlayerA", "PlayerB", "PlayerC"])
            self.assertIn("01_1.21.8_WorldA", (root / "dist" / "index.html").read_text(encoding="utf-8"))
            self.assertIn("WorldB", (root / "dist" / "summary.md").read_text(encoding="utf-8"))

    def test_single_job_mutex_rejects_concurrent_start(self):
        import threading
        from save_importer import ImportBusyError, ImportJobManager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root)
            s1 = make_minimal_world(Path(tmp) / "in" / "SlowWorld", level_name="SlowWorld")
            gate = threading.Event()

            def slow_render(info, unmined_exe, assets_dir, maps_dir, enable_web_map=True):
                gate.wait(timeout=3.0)
                return [], [], {}

            mgr = ImportJobManager(
                root,
                map_renderer_fn=slow_render,
                icon_extractor_fn=lambda *a, **kw: {"available": []},
                unmined_finder_fn=lambda _: Path("unmined-cli.exe"),
            )
            mgr.start_job([{"source_path": str(s1), "target_name": "01_1.21.8_SlowWorld"}])
            try:
                with self.assertRaises(ImportBusyError):
                    mgr.start_job([{"source_path": str(s1), "target_name": "02_1.21.8_SlowWorld"}])
            finally:
                gate.set()
            job = self._wait_job(mgr)
            self.assertEqual(job["status"], "completed")

    def test_single_save_failure_rolls_back_and_continues_batch(self):
        from save_importer import ImportJobManager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root)
            s1 = make_minimal_world(Path(tmp) / "in" / "BrokenWorld", level_name="BrokenWorld", seed=1)
            s2 = make_minimal_world(Path(tmp) / "in" / "GoodWorld", level_name="GoodWorld", seed=2)

            def flaky_render(info, unmined_exe, assets_dir, maps_dir, enable_web_map=True):
                (maps_dir / info["id"]).mkdir(parents=True, exist_ok=True)
                (assets_dir / info["id"]).mkdir(parents=True, exist_ok=True)
                if info["id"] == "01_1.21.8_BrokenWorld":
                    raise RuntimeError("unmined render crashed")
                return [], [], {}

            mgr = ImportJobManager(
                root,
                map_renderer_fn=flaky_render,
                icon_extractor_fn=lambda *a, **kw: {"available": []},
                unmined_finder_fn=lambda _: Path("unmined-cli.exe"),
            )
            mgr.start_job([
                {"source_path": str(s1), "target_name": "01_1.21.8_BrokenWorld"},
                {"source_path": str(s2), "target_name": "02_1.21.8_GoodWorld"},
            ])
            job = self._wait_job(mgr)

            self.assertEqual(job["status"], "completed_with_errors")
            self.assertEqual(job["items"][0]["stage"], "failed")
            self.assertIn("unmined render crashed", job["items"][0]["error"])
            self.assertEqual(job["items"][1]["stage"], "done")
            # Half-baked copy and dist cache for BrokenWorld must be cleaned up
            self.assertFalse((root / "saves" / "01_1.21.8_BrokenWorld").exists())
            self.assertFalse((root / "dist" / "maps" / "01_1.21.8_BrokenWorld").exists())
            self.assertFalse((root / "dist" / "assets" / "01_1.21.8_BrokenWorld").exists())
            # GoodWorld succeeded and merged
            self.assertTrue((root / "saves" / "02_1.21.8_GoodWorld").is_dir())
            data = json.loads((root / "dist" / "data.json").read_text(encoding="utf-8"))
            self.assertEqual([s["id"] for s in data["saves"]], ["02_1.21.8_GoodWorld"])

    def test_rejects_path_traversal_target_name(self):
        from save_importer import ImportJobManager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root)
            s1 = make_minimal_world(Path(tmp) / "in" / "Safe", level_name="Safe")
            mgr = ImportJobManager(root)
            with self.assertRaises(ValueError):
                mgr.start_job([{"source_path": str(s1), "target_name": "../escape"}])
            with self.assertRaises(ValueError):
                mgr.start_job([{"source_path": str(s1), "target_name": "CON"}])
            with self.assertRaises(ValueError):
                mgr.start_job([{"source_path": str(s1), "target_name": "world."}])

    def test_mid_copy_failure_cleans_up_partial_directory(self):
        from unittest import mock
        from save_importer import ImportJobManager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root)
            s1 = make_minimal_world(Path(tmp) / "in" / "HalfCopy", level_name="HalfCopy")

            def broken_copytree(src, dst):
                Path(dst).mkdir(parents=True, exist_ok=True)
                (Path(dst) / "partial.bin").write_bytes(b"incomplete")
                raise OSError("disk full")

            mgr = ImportJobManager(root)
            with mock.patch("save_importer.shutil.copytree", side_effect=broken_copytree):
                mgr.start_job([{"source_path": str(s1), "target_name": "01_1.21.8_HalfCopy"}])
                job = self._wait_job(mgr)

            self.assertEqual(job["status"], "completed_with_errors")
            self.assertEqual(job["items"][0]["stage"], "failed")
            self.assertIn("disk full", job["items"][0]["error"])
            self.assertFalse((root / "saves" / "01_1.21.8_HalfCopy").exists())

    def test_empty_seed_worlds_are_not_flagged_as_duplicate(self):
        from save_importer import scan_import_candidates

        existing = [{"id": "01_unknown_NewWorld", "level_name": "New World", "seed": "", "playtime_hours": 0.0}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root, existing_saves=existing)
            w = Path(tmp) / "incoming" / "nw"
            w.mkdir(parents=True)
            data = Compound({
                "LevelName": String("New World"),
                "Version": Compound({"Name": String("1.21.8")}),
                "GameType": Int(0),
                "Time": Long(0),
                "LastPlayed": Long(0),
            })
            nbtlib.File({"Data": data}).save(w / "level.dat")
            cands = scan_import_candidates(w, root)
            self.assertEqual(len(cands), 1)
            self.assertFalse(cands[0]["is_duplicate"])

    def test_legacy_mcr_skips_unmined_exe_lookup(self):
        from save_importer import ImportJobManager

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            setup_project_skeleton(root)
            w = Path(tmp) / "incoming" / "BetaWorld"
            w.mkdir(parents=True)
            data = Compound({
                "LevelName": String("BetaWorld"),
                "version": Int(19132),
                "GameType": Int(0),
                "RandomSeed": Long(777),
                "Time": Long(72000),
                "LastPlayed": Long(0),
            })
            nbtlib.File({"Data": data}).save(w / "level.dat")
            (w / "region").mkdir()
            (w / "region" / "r.0.0.mcr").write_bytes(b"beta")

            def fail_finder(_):
                raise FileNotFoundError("unmined-cli.exe not found")

            seen_exe = []

            def fake_render(info, unmined_exe, assets_dir, maps_dir, enable_web_map=True):
                seen_exe.append(unmined_exe)
                return [], [], {}

            mgr = ImportJobManager(
                root,
                map_renderer_fn=fake_render,
                icon_extractor_fn=lambda *a, **kw: {"available": []},
                unmined_finder_fn=fail_finder,
            )
            mgr.start_job([{"source_path": str(w), "target_name": "01_Beta1.8_BetaWorld"}])
            job = self._wait_job(mgr)

            self.assertEqual(job["status"], "completed")
            self.assertEqual(seen_exe, [None])
            self.assertFalse(any(p.suffix == ".tmp" for p in (root / "dist").iterdir()))


if __name__ == "__main__":
    unittest.main()
