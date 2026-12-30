"""Cold-backup save importer: scan local folders, manage player roster, and run async incremental builds."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import nbtlib

from icon_extractor import collect_item_ids, extract_item_icons
from map_renderer import find_unmined_exe, render_save_maps
from nbt_parser import GAME_MODE_ZH, detect_layout, format_ts_ms, get_dir_size_bytes, parse_save
from uuid_resolver import UuidResolver

INVALID_FS_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
LEADING_INDEX_RE = re.compile(r"^(\d+)_")


def _save_newest_sort_key(s: dict[str, Any]) -> tuple[int, int, str]:
    imported_ms = int(s.get("imported_at_ms") or 0)
    idx_raw = str(s.get("index", ""))
    try:
        idx_num = int(idx_raw)
    except ValueError:
        idx_num = -1
    return (imported_ms, idx_num, str(s.get("id", "")).lower())


def _load_json(path: Path, default: Any) -> Any:
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:
            pass
    return default


def _load_config(project_root: Path) -> dict[str, Any]:
    default = {
        "saves_dir": "saves",
        "demo_saves": [],
        "offline_name_hints": [],
        "real_player_names": [],
        "uuid_aliases": {},
    }
    for name in ("config.json", "config.example.json"):
        p = project_root / name
        if p.is_file():
            data = _load_json(p, None)
            if isinstance(data, dict):
                return {**default, **data}
    return default


def _resolve_saves_dir(project_root: Path, config: dict) -> Path:
    p = Path(config["saves_dir"])
    if not p.is_absolute():
        return (project_root / p).resolve()
    return p


def build_player_roster(config: dict, overrides: dict | None = None) -> list[str]:
    """Merge configured real_player_names with bound uuid_aliases, preserving order and deduping case-insensitively."""
    overrides = overrides or {}
    seen: set[str] = set()
    roster: list[str] = []

    def add(raw: Any) -> None:
        if not isinstance(raw, str):
            return
        name = raw.strip()
        if not name:
            return
        key = name.lower()
        if key not in seen:
            seen.add(key)
            roster.append(name)

    for name in config.get("real_player_names", []) or []:
        add(name)
    for alias in (config.get("uuid_aliases", {}) or {}).values():
        add(alias)
    for alias in (overrides.get("uuid_aliases", {}) or {}).values():
        add(alias)
    return roster


def sanitize_name_segment(raw: str, fallback: str = "world") -> str:
    cleaned = INVALID_FS_CHARS_RE.sub("_", str(raw or "").strip())
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip(" ._")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    return cleaned[:64]


def resolve_unique_target_name(saves_dir: Path, desired_name: str, reserved: set[str] | None = None) -> str:
    reserved_low = {r.lower() for r in (reserved or set())}
    existing_low = {p.name.lower() for p in saves_dir.iterdir()} if saves_dir.is_dir() else set()
    taken = reserved_low | existing_low

    candidate = desired_name.strip()
    if candidate.lower() not in taken:
        return candidate

    idx = 2
    while True:
        alt = f"{candidate}_{idx}"
        if alt.lower() not in taken:
            return alt
        idx += 1


def _next_save_index(saves_dir: Path, existing_saves: list[dict]) -> int:
    max_idx = 0
    if saves_dir.is_dir():
        for entry in saves_dir.iterdir():
            if entry.is_dir():
                m = LEADING_INDEX_RE.match(entry.name)
                if m:
                    max_idx = max(max_idx, int(m.group(1)))
    for s in existing_saves:
        m = LEADING_INDEX_RE.match(str(s.get("id", "")))
        if m:
            max_idx = max(max_idx, int(m.group(1)))
    return max_idx + 1


def peek_save_metadata(save_path: Path) -> dict[str, Any]:
    """Lightweight read-only metadata probe for import candidates (reads level.dat only plus size)."""
    layout = detect_layout(save_path)
    lv_root = nbtlib.load(save_path / "level.dat")
    data = lv_root["Data"]

    level_name = str(data.get("LevelName", save_path.name))
    if "Version" in data and isinstance(data["Version"], dict):
        mc_version = str(data["Version"].get("Name", "未知"))
    elif int(data.get("version", 0)) == 19132:
        mc_version = "Beta1.8"
    else:
        mc_version = "未知"

    gm_code = int(data.get("GameType", 0))
    hardcore = False
    if "difficulty_settings" in data and isinstance(data["difficulty_settings"], dict):
        hardcore = bool(int(data["difficulty_settings"].get("hardcore", 0)))
    elif "hardcore" in data:
        hardcore = bool(int(data.get("hardcore", 0)))
    game_mode = "极限" if hardcore else GAME_MODE_ZH.get(gm_code, "未知")

    seed = ""
    if layout == "26.2+":
        wgs_file = save_path / "data" / "minecraft" / "world_gen_settings.dat"
        if wgs_file.is_file():
            try:
                wgs = nbtlib.load(wgs_file)
                if "data" in wgs and "seed" in wgs["data"]:
                    seed = str(int(wgs["data"]["seed"]))
            except Exception:
                pass
    if not seed and "WorldGenSettings" in data and isinstance(data["WorldGenSettings"], dict):
        if "seed" in data["WorldGenSettings"]:
            seed = str(int(data["WorldGenSettings"]["seed"]))
    if not seed and "RandomSeed" in data:
        seed = str(int(data["RandomSeed"]))

    time_ticks = int(data.get("Time", 0))
    if layout == "26.2+":
        clk_file = save_path / "data" / "minecraft" / "world_clocks.dat"
        if clk_file.is_file():
            try:
                clk = nbtlib.load(clk_file)
                ov = clk.get("data", {}).get("minecraft:overworld", {})
                if "total_ticks" in ov:
                    time_ticks = max(time_ticks, int(ov["total_ticks"]))
            except Exception:
                pass
    playtime_hours = round(time_ticks / 72000.0, 1)

    last_played_ms = int(data.get("LastPlayed", 0))
    size_bytes = get_dir_size_bytes(save_path)

    return {
        "source_path": str(save_path.resolve()),
        "source_folder": save_path.name,
        "level_name": level_name,
        "mc_version": mc_version,
        "layout": layout,
        "game_mode": game_mode,
        "seed": seed,
        "playtime_hours": playtime_hours,
        "last_played": format_ts_ms(last_played_ms),
        "size_mb": round(size_bytes / (1024 * 1024), 1),
    }


def _find_world_dirs(root: Path, max_depth: int = 4) -> list[Path]:
    found: list[Path] = []
    if (root / "level.dat").is_file():
        return [root]

    def walk(cur: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            entries = sorted([e for e in cur.iterdir() if e.is_dir()], key=lambda p: p.name.lower())
        except OSError:
            return
        for entry in entries:
            if (entry / "level.dat").is_file():
                found.append(entry)
            else:
                walk(entry, depth + 1)

    walk(root, 1)
    return found


def scan_import_candidates(source_dir: str | Path, project_root: Path) -> list[dict[str, Any]]:
    raw_str = str(source_dir or "").strip().strip('"').strip("'")
    if not raw_str:
        raise ValueError("请输入本机存档文件夹路径")
    src_path = Path(raw_str)
    if not src_path.exists() or not src_path.is_dir():
        raise ValueError(f"文件夹不存在或无法访问：{src_path}")
    src_resolved = src_path.resolve()

    config = _load_config(project_root)
    saves_dir = _resolve_saves_dir(project_root, config)
    dist_data = _load_json(project_root / "dist" / "data.json", {"saves": []})
    existing_saves = dist_data.get("saves", []) or []

    # Duplicate signature: (seed, level_name, playtime_hours) — skip empty seed to avoid false positives
    dup_lookup: dict[tuple[str, str, float], str] = {}
    for s in existing_saves:
        seed_val = str(s.get("seed", "")).strip()
        if not seed_val:
            continue
        key = (seed_val, str(s.get("level_name", "")), round(float(s.get("playtime_hours", 0.0)), 1))
        if key not in dup_lookup:
            dup_lookup[key] = str(s.get("id", ""))

    world_dirs = _find_world_dirs(src_resolved)
    next_idx = _next_save_index(saves_dir, existing_saves)
    reserved: set[str] = set()
    candidates: list[dict[str, Any]] = []

    for wdir in world_dirs:
        try:
            meta = peek_save_metadata(wdir)
        except Exception as e:
            candidates.append({
                "source_path": str(wdir.resolve()),
                "source_folder": wdir.name,
                "level_name": wdir.name,
                "mc_version": "未知",
                "game_mode": "未知",
                "seed": "",
                "playtime_hours": 0.0,
                "last_played": "",
                "size_mb": 0.0,
                "suggested_name": "",
                "is_duplicate": False,
                "duplicate_of": "",
                "selected": False,
                "error": f"读取 level.dat 失败：{e}",
            })
            continue

        ver_seg = sanitize_name_segment(meta["mc_version"], fallback="unknown")
        name_seg = sanitize_name_segment(meta["level_name"], fallback=sanitize_name_segment(wdir.name, "world"))
        base_target = f"{next_idx:02d}_{ver_seg}_{name_seg}"
        unique_target = resolve_unique_target_name(saves_dir, base_target, reserved)
        reserved.add(unique_target)
        next_idx += 1

        seed_str = str(meta["seed"]).strip()
        sig = (seed_str, str(meta["level_name"]), round(float(meta["playtime_hours"]), 1))
        dup_of = dup_lookup.get(sig, "") if seed_str else ""
        is_dup = bool(dup_of)

        meta.update({
            "suggested_name": unique_target,
            "is_duplicate": is_dup,
            "duplicate_of": dup_of,
            "selected": not is_dup,
            "error": "",
        })
        candidates.append(meta)

    return candidates


class ImportBusyError(RuntimeError):
    """Raised when attempting to start a new import job while another one is running."""


WINDOWS_RESERVED_NAMES = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


def validate_target_name(name: Any) -> str:
    if not isinstance(name, str):
        raise ValueError("非法的目标目录名")
    val = name.strip()
    stem = val.split(".", 1)[0].lower()
    if (
        not val
        or val in (".", "..")
        or val.endswith(".")
        or "/" in val
        or "\\" in val
        or Path(val).name != val
        or INVALID_FS_CHARS_RE.search(val)
        or stem in WINDOWS_RESERVED_NAMES
    ):
        raise ValueError(f"非法的目标目录名：{name}")
    return val


def _is_relative_to(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


class ImportJobManager:
    """Single-flight async cold-backup import orchestrator with per-save rollback."""

    def __init__(
        self,
        project_root: Path,
        data_lock: threading.Lock | None = None,
        map_renderer_fn: Callable[..., Any] | None = None,
        icon_extractor_fn: Callable[..., Any] | None = None,
        unmined_finder_fn: Callable[[Path], Path] | None = None,
    ):
        self.project_root = Path(project_root).resolve()
        self.data_lock = data_lock or threading.Lock()
        self.map_renderer_fn = map_renderer_fn or render_save_maps
        self.icon_extractor_fn = icon_extractor_fn or extract_item_icons
        self.unmined_finder_fn = unmined_finder_fn or find_unmined_exe
        self._state_lock = threading.Lock()
        self._current_job: dict[str, Any] | None = None

    def get_status(self) -> dict[str, Any] | None:
        with self._state_lock:
            if self._current_job is None:
                return None
            return copy.deepcopy(self._current_job)

    def _update_item(self, idx: int, **fields: Any) -> None:
        with self._state_lock:
            if self._current_job is None:
                return
            item = self._current_job["items"][idx]
            item.update(fields)
            done_n = sum(1 for x in self._current_job["items"] if x["stage"] in ("done", "failed"))
            self._current_job["completed_count"] = done_n
            self._current_job["failed_count"] = sum(1 for x in self._current_job["items"] if x["stage"] == "failed")
            self._current_job["success_count"] = sum(1 for x in self._current_job["items"] if x["stage"] == "done")

    def start_job(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        if not isinstance(items, list) or not items:
            raise ValueError("请至少选择一个要导入的存档")

        normalized: list[dict[str, Any]] = []
        seen_targets: set[str] = set()
        for raw in items:
            src_raw = str(raw.get("source_path", "")).strip()
            if not src_raw:
                raise ValueError("缺少源存档路径")
            src_path = Path(src_raw)
            if not src_path.is_dir() or not (src_path / "level.dat").is_file():
                raise ValueError(f"无效的 Minecraft 存档目录（缺少 level.dat）：{src_path}")
            target_name = validate_target_name(raw.get("target_name", ""))
            low = target_name.lower()
            if low in seen_targets:
                raise ValueError(f"目标目录名重复：{target_name}")
            seen_targets.add(low)
            normalized.append({
                "source_path": str(src_path.resolve()),
                "target_name": target_name,
                "stage": "pending",
                "message": "等待处理",
                "error": "",
            })

        with self._state_lock:
            if self._current_job and self._current_job.get("status") == "running":
                raise ImportBusyError("当前已有正在进行的导入任务，请等待完成后再试")
            job = {
                "job_id": uuid.uuid4().hex[:12],
                "status": "running",
                "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "finished_at": "",
                "total_count": len(normalized),
                "completed_count": 0,
                "success_count": 0,
                "failed_count": 0,
                "items": normalized,
            }
            self._current_job = job
            snapshot = copy.deepcopy(job)

        t = threading.Thread(target=self._run_job, args=(normalized,), daemon=True)
        t.start()
        return snapshot

    def _run_job(self, items: list[dict[str, Any]]) -> None:
        from build_archive import (
            _cleanup_save_dist_dirs,
            apply_overrides_to_payload,
            compute_auto_category,
            load_overrides,
            write_dist_files,
        )

        config = _load_config(self.project_root)
        overrides = load_overrides(self.project_root)
        saves_dir = _resolve_saves_dir(self.project_root, config)
        saves_dir.mkdir(parents=True, exist_ok=True)
        dist_dir = self.project_root / "dist"
        assets_dir = dist_dir / "assets"
        maps_dir = dist_dir / "maps"
        icons_dir = dist_dir / "icons"
        cache_dir = self.project_root / "cache"
        assets_dir.mkdir(parents=True, exist_ok=True)
        maps_dir.mkdir(parents=True, exist_ok=True)
        icons_dir.mkdir(parents=True, exist_ok=True)
        cache_dir.mkdir(parents=True, exist_ok=True)

        for idx, item in enumerate(items):
            src_dir = Path(item["source_path"]).resolve()
            requested_target = item["target_name"]
            dst_dir: Path | None = None
            created_dst = False
            touched_dist = False
            final_name = requested_target

            try:
                # Reload latest overrides per save so mid-batch alias bindings affect auto_category too
                overrides = load_overrides(self.project_root)
                all_aliases = {
                    **{k.lower(): v for k, v in (config.get("uuid_aliases", {}) or {}).items()},
                    **{k.lower(): v for k, v in (overrides.get("uuid_aliases", {}) or {}).items()},
                }
                roster = build_player_roster(config, overrides)
                real_names_set = {n.strip().lower() for n in roster}

                # 1. Copy source directory into saves_dir (read-only on source)
                final_name = resolve_unique_target_name(saves_dir, requested_target)
                dst_dir = (saves_dir / final_name).resolve()
                if dst_dir.parent != saves_dir.resolve():
                    raise ValueError("非法的目标路径")
                if _is_relative_to(dst_dir, src_dir):
                    raise ValueError("不能将源目录复制到其自身子目录中")

                self._update_item(idx, target_name=final_name, stage="copying", message="正在复制存档文件…")
                # Mark created BEFORE copytree so a mid-copy failure still rolls back the partial folder
                created_dst = not dst_dir.exists()
                shutil.copytree(src_dir, dst_dir)

                # 2. Parse NBT metadata & player data
                self._update_item(idx, stage="parsing", message="正在解析 NBT 与玩家数据…")
                info = parse_save(dst_dir)

                # 3. Resolve player UUIDs (always online-enabled per spec)
                resolver = UuidResolver(
                    cache_path=cache_dir / "uuid_cache.json",
                    candidate_names=config.get("offline_name_hints", []),
                    uuid_aliases=all_aliases,
                    real_player_names=roster,
                    online_lookup=True,
                )
                resolver.add_candidates(info.get("gca_player_names", []))
                for p in info["players"]:
                    r = resolver.resolve(p["uuid"], total_items=p.get("total_items", 0))
                    p["name"] = r["name"]
                    p["source"] = r["source"]
                    p["is_real"] = r.get("is_real", False)
                    p["is_bot"] = r.get("is_bot", False)
                resolver.save()

                info["players"].sort(
                    key=lambda p: (
                        0 if p.get("is_bot", False) else 1,
                        1 if p.get("total_items", 0) > 0 else 0,
                        p.get("stats", {}).get("play_time_hours", 0),
                        p.get("total_items", 0),
                    ),
                    reverse=True,
                )
                info["auto_category"] = compute_auto_category(info, real_names_set)

                touched_dist = True
                icon_file = None
                if info["has_icon"]:
                    dst_icon = assets_dir / info["id"] / "icon.png"
                    dst_icon.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dst_dir / "icon.png", dst_icon)
                    icon_file = f"assets/{info['id']}/icon.png"
                info["icon_file"] = icon_file

                # 4. Render interactive 2D web tile maps via uNmINeD (skip exe lookup only for legacy .mcr fallback)
                self._update_item(idx, stage="rendering", message="正在渲染 2D 交互地图…")
                unmined_exe = None if info.get("layout") == "legacy_mcregion" else self.unmined_finder_fn(self.project_root)
                views, maps, _hotspots = self.map_renderer_fn(
                    info, unmined_exe, assets_dir, maps_dir, enable_web_map=True
                )
                info["views"] = views
                info["maps"] = maps
                info.pop("region_dirs", None)

                # 5. Incrementally extract missing item/block icons OUTSIDE data_lock to avoid blocking HTTP APIs
                self._update_item(idx, stage="icons", message="正在增量提取物品图标…")
                with self.data_lock:
                    snapshot_data = _load_json(dist_dir / "data.json", {"saves": []})
                    existing_for_icons = [s for s in snapshot_data.get("saves", []) if s.get("id") != info["id"]]
                item_ids = collect_item_ids(existing_for_icons + [info])
                icon_report = self.icon_extractor_fn(self.project_root, item_ids, icons_dir, force=False)

                # 6. Atomically merge into dist/data.json, index.html, summary.md under data_lock
                self._update_item(idx, stage="saving", message="正在更新归档库数据…")
                with self.data_lock:
                    cur_data = _load_json(dist_dir / "data.json", {
                        "mode": "all",
                        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                        "saves_dir": str(saves_dir),
                        "icons": [],
                        "saves": [],
                    })
                    latest_overrides = load_overrides(self.project_root)
                    cur_saves = [s for s in cur_data.get("saves", []) if s.get("id") != info["id"]]
                    max_existing_ms = max((int(s.get("imported_at_ms") or 0) for s in cur_saves), default=0)
                    now_ms = int(time.time() * 1000)
                    info["imported_at_ms"] = max(now_ms, max_existing_ms + 1)
                    info["imported_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    cur_saves.append(info)
                    cur_saves.sort(key=_save_newest_sort_key, reverse=True)
                    cur_data["saves"] = cur_saves
                    cur_data["saves_dir"] = str(saves_dir)
                    if icon_report and "available" in icon_report:
                        cur_data["icons"] = icon_report["available"]
                    apply_overrides_to_payload(cur_data, config, latest_overrides)
                    write_dist_files(self.project_root, cur_data)

                self._update_item(idx, stage="done", message=f"已导入为 {final_name}", error="")
            except Exception as e:
                if created_dst and dst_dir is not None and dst_dir.exists():
                    shutil.rmtree(dst_dir, ignore_errors=True)
                if touched_dist:
                    _cleanup_save_dist_dirs(self.project_root, final_name)
                self._update_item(idx, stage="failed", message="导入失败（已回滚）", error=str(e))

        with self._state_lock:
            if self._current_job is not None:
                failed = sum(1 for x in self._current_job["items"] if x["stage"] == "failed")
                self._current_job["status"] = "completed_with_errors" if failed > 0 else "completed"
                self._current_job["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
