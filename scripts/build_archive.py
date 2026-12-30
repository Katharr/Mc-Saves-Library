"""Orchestrate read-only parsing, UUID resolution, two-stage web tile maps, icon extraction, and HTML gallery build."""

from __future__ import annotations
import argparse
import json
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from icon_extractor import collect_item_ids, extract_item_icons
from map_renderer import find_unmined_exe, render_save_maps
from nbt_parser import parse_save
from save_importer import build_player_roster
from uuid_resolver import UuidResolver, classify_is_bot


def compute_auto_category(info: dict, real_player_names: set[str]) -> str:
    sid = info["id"].lower()
    lname = info["level_name"].lower()
    if info["layout"] == "legacy_mcregion" or "skyblock" in sid or "skyblock" in lname or "空岛" in lname:
        return "空岛/下载地图"
    tech_keywords = ("猪人", "刷沙", "袭击", "贝塔", "塔", "机", "farm")
    if info["game_mode"] == "创造" and (
        info["playtime_hours"] >= 1.0 or any(k in sid or k in lname for k in tech_keywords)
    ):
        return "红石/工程模板"
    has_real_trace = any(
        (not p.get("is_bot", False))
        and (p.get("name", "").lower() in real_player_names or p.get("source") in ("alias", "offline-pcl2"))
        and (p.get("stats", {}).get("play_time_hours", 0) >= 0.5 or p.get("total_items", 0) >= 5)
        for p in info.get("players", [])
    )
    if has_real_trace or (info["game_mode"] == "生存" and info["playtime_hours"] >= 1.0):
        return "真人游玩档"
    return "新建/测试档"


DEFAULT_CONFIG = {
    "saves_dir": "saves",
    "demo_saves": [],
    "offline_name_hints": [],
    "real_player_names": [],
    "uuid_aliases": {},
}


def load_config(project_root: Path) -> dict:
    for name in ("config.json", "config.example.json"):
        p = project_root / name
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8-sig"))
                return {**DEFAULT_CONFIG, **raw}
            except Exception:
                pass
    return dict(DEFAULT_CONFIG)


def load_overrides(project_root: Path) -> dict:
    p = project_root / "user_overrides.json"
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception:
            pass
    return {"uuid_aliases": {}, "saves": {}}


def write_summary_md(out_path: Path, saves: list[dict], mode: str) -> None:
    lines = [
        f"# Mc-Saves-Library 归档摘要（{mode}）",
        "",
        f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} · 共 {len(saves)} 个存档（源目录只读未改动）",
        "",
        "| 编号 | 分类 | 游戏内世界名 | 版本 | 模式 | 时长 | 体积 | 真人玩家 | 交互地图覆盖 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for s in saves:
        real_names = [p["name"] for p in s["players"] if not p.get("is_bot", False)]
        p_desc = ", ".join(real_names[:4]) if real_names else f"({len(s['players'])} 个假人/空档)"
        maps = s.get("maps", [])
        if maps:
            m_desc = " + ".join(f"{m['label']}({m['rendered_regions']}区)" for m in maps)
        else:
            m_desc = "2D 兜底图" if s.get("views") else "无"
        lines.append(
            f"| **{s['index']}** | {s.get('category','')} | {s['level_name']} | {s['mc_version']} | {s['game_mode']} | "
            f"{s['playtime_hours']} h | {s['size_mb']} MB | {p_desc} | {m_desc} |"
        )
    _atomic_write_text(out_path, "\n".join(lines) + "\n")


def apply_overrides_to_payload(payload: dict, config: dict, overrides: dict) -> dict:
    aliases = {
        **{k.lower(): v for k, v in config.get("uuid_aliases", {}).items()},
        **{k.lower(): v for k, v in overrides.get("uuid_aliases", {}).items()},
    }
    roster = build_player_roster(config, overrides)
    real_names = {n.strip().lower() for n in roster}
    save_ovs = overrides.get("saves", {})

    for s in payload.get("saves", []):
        for p in s.get("players", []):
            uid = p["uuid"].lower()
            if uid in aliases and aliases[uid].strip():
                p["name"] = aliases[uid].strip()
                p["source"] = "alias"
                p["is_real"] = True
                p["is_bot"] = False
            elif p.get("source") == "alias":
                pass
            else:
                p["is_bot"] = classify_is_bot(
                    p["name"], p.get("source", ""), p.get("total_items", 0), real_names, uid
                )
                p["is_real"] = not p["is_bot"]

        s["players"].sort(
            key=lambda p: (
                0 if p.get("is_bot", False) else 1,
                1 if p.get("total_items", 0) > 0 else 0,
                p.get("stats", {}).get("play_time_hours", 0),
                p.get("total_items", 0),
            ),
            reverse=True,
        )

        ov = save_ovs.get(s["id"], {})
        s["auto_category"] = s.get("auto_category") or compute_auto_category(s, real_names)
        s["category"] = ov.get("category") or s["auto_category"]
        s["note"] = ov.get("note", "")
        s["cover_file"] = ov.get("cover_file", "")

    payload["player_roster"] = roster
    payload["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    return payload


def write_dist_files(project_root: Path, payload: dict) -> None:
    dist_dir = project_root / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    json_str = json.dumps(payload, ensure_ascii=False, indent=2)
    safe_json = json_str.replace("</script>", "<\\/script>")
    template = (project_root / "web" / "template.html").read_text(encoding="utf-8")
    html_str = template.replace("/*__DATA_PLACEHOLDER__*/null", safe_json)

    _atomic_write_text(dist_dir / "data.json", json_str)
    _atomic_write_text(dist_dir / "index.html", html_str)
    write_summary_md(dist_dir / "summary.md", payload["saves"], payload["mode"])


def _atomic_write_text(path: Path, content: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def apply_overrides_and_rebuild_html(project_root: Path) -> dict:
    config = load_config(project_root)
    overrides = load_overrides(project_root)
    data = json.loads((project_root / "dist" / "data.json").read_text(encoding="utf-8"))
    apply_overrides_to_payload(data, config, overrides)
    write_dist_files(project_root, data)
    return data


def resolve_saves_dir(project_root: Path, config: dict) -> Path:
    p = Path(config["saves_dir"])
    if not p.is_absolute():
        return (project_root / p).resolve()
    return p


def _cleanup_save_dist_dirs(project_root: Path, save_id: str) -> list[str]:
    if (
        not isinstance(save_id, str)
        or not save_id.strip()
        or save_id in (".", "..")
        or "/" in save_id
        or "\\" in save_id
        or Path(save_id).name != save_id
    ):
        return []
    cleaned: list[str] = []
    dist_dir = project_root / "dist"
    for sub in ("maps", "assets"):
        parent = (dist_dir / sub).resolve()
        if not parent.is_dir():
            continue
        target = (parent / save_id).resolve()
        if target.parent == parent and target.is_dir():
            shutil.rmtree(target)
            cleaned.append(f"dist/{sub}/{save_id}")
    return cleaned


def prune_orphan_dist_dirs(project_root: Path, valid_ids: set[str]) -> list[str]:
    cleaned: list[str] = []
    dist_dir = project_root / "dist"
    for sub in ("maps", "assets"):
        parent = (dist_dir / sub).resolve()
        if not parent.is_dir():
            continue
        for entry in sorted(parent.iterdir()):
            if entry.is_dir() and entry.name not in valid_ids:
                resolved = entry.resolve()
                if resolved.parent == parent:
                    shutil.rmtree(resolved)
                    cleaned.append(f"dist/{sub}/{entry.name}")
    return cleaned


def soft_delete_save(project_root: Path, save_id: str) -> dict:
    if (
        not isinstance(save_id, str)
        or not save_id.strip()
        or save_id in (".", "..")
        or "/" in save_id
        or "\\" in save_id
        or Path(save_id).name != save_id
    ):
        raise ValueError("非法的存档 ID")

    config = load_config(project_root)
    saves_dir = resolve_saves_dir(project_root, config)
    data = json.loads((project_root / "dist" / "data.json").read_text(encoding="utf-8"))

    if not any(s.get("id") == save_id for s in data.get("saves", [])):
        raise KeyError(f"存档不存在或已移除：{save_id}")

    saves_root = saves_dir.resolve()
    src_dir = (saves_dir / save_id).resolve()
    if src_dir.parent != saves_root:
        raise ValueError("非法的存档路径")
    if not src_dir.is_dir():
        raise FileNotFoundError(f"源存档目录不存在：{src_dir}")

    delete_dir = project_root / "delete"
    delete_dir.mkdir(parents=True, exist_ok=True)

    dest_dir = delete_dir / save_id
    if dest_dir.exists():
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        candidate = delete_dir / f"{save_id}_{ts}"
        idx = 1
        while candidate.exists():
            candidate = delete_dir / f"{save_id}_{ts}_{idx}"
            idx += 1
        dest_dir = candidate

    shutil.move(str(src_dir), str(dest_dir))
    cleaned_cache = _cleanup_save_dist_dirs(project_root, save_id)

    data["saves"] = [s for s in data.get("saves", []) if s.get("id") != save_id]
    data["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    write_dist_files(project_root, data)

    return {
        "ok": True,
        "deleted_id": save_id,
        "moved_from": str(src_dir),
        "moved_to": str(dest_dir),
        "moved_name": dest_dir.name,
        "cleaned_cache": cleaned_cache,
        "data": data,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Mc-Saves-Library offline HTML gallery.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--demo", action="store_true", help="Build demo saves from config.json (default)")
    group.add_argument("--all", action="store_true", help="Build all saves in saves_dir")
    parser.add_argument("--no-web-map", action="store_true", help="Skip uNmINeD interactive web maps")
    parser.add_argument("--force-icons", action="store_true", help="Regenerate all extracted item icons")
    parser.add_argument("--offline", action="store_true", help="Disable online UUID lookup")
    args = parser.parse_args()

    mode = "all" if args.all else "demo"
    config = load_config(PROJECT_ROOT)
    overrides = load_overrides(PROJECT_ROOT)
    saves_dir = resolve_saves_dir(PROJECT_ROOT, config)
    dist_dir = PROJECT_ROOT / "dist"
    assets_dir = dist_dir / "assets"
    maps_dir = dist_dir / "maps"
    icons_dir = dist_dir / "icons"
    cache_dir = PROJECT_ROOT / "cache"
    assets_dir.mkdir(parents=True, exist_ok=True)
    maps_dir.mkdir(parents=True, exist_ok=True)
    icons_dir.mkdir(parents=True, exist_ok=True)

    if mode == "demo":
        targets = [saves_dir / name for name in config["demo_saves"]]
    else:
        targets = sorted([p for p in saves_dir.iterdir() if p.is_dir()])

    unmined_exe = find_unmined_exe(PROJECT_ROOT)
    all_aliases = {
        **{k.lower(): v for k, v in (config.get("uuid_aliases", {}) or {}).items()},
        **{k.lower(): v for k, v in (overrides.get("uuid_aliases", {}) or {}).items()},
    }
    real_names_list = build_player_roster(config, overrides)
    real_names_set = {n.strip().lower() for n in real_names_list}

    resolver = UuidResolver(
        cache_path=cache_dir / "uuid_cache.json",
        candidate_names=config.get("offline_name_hints", []),
        uuid_aliases=all_aliases,
        real_player_names=real_names_list,
        online_lookup=not args.offline,
    )

    existing_import_meta: dict[str, tuple[int, str]] = {}
    prev_data_file = dist_dir / "data.json"
    if prev_data_file.is_file():
        try:
            prev_payload = json.loads(prev_data_file.read_text(encoding="utf-8-sig"))
            for prev_s in prev_payload.get("saves", []) or []:
                sid = prev_s.get("id")
                ims = prev_s.get("imported_at_ms")
                if sid and ims:
                    existing_import_meta[str(sid)] = (int(ims), str(prev_s.get("imported_at", "")))
        except Exception:
            pass

    print(f"[info] Mode={mode}, targets={len(targets)}, unmined={unmined_exe.name}, web_maps={not args.no_web_map}")
    results: list[dict] = []
    t0 = time.time()

    for target in targets:
        if not target.is_dir():
            print(f"[skip] Not a directory (or missing): {target}")
            continue
        ts = time.time()
        print(f"\n=== Processing {target.name} ===")
        info = parse_save(target)
        resolver.add_candidates(info.get("gca_player_names", []))

        for p in info["players"]:
            r = resolver.resolve(p["uuid"], total_items=p.get("total_items", 0))
            p["name"] = r["name"]
            p["source"] = r["source"]
            p["is_real"] = r.get("is_real", False)
            p["is_bot"] = r.get("is_bot", False)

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

        icon_file = None
        if info["has_icon"]:
            dst_icon = assets_dir / info["id"] / "icon.png"
            dst_icon.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target / "icon.png", dst_icon)
            icon_file = f"assets/{info['id']}/icon.png"
        info["icon_file"] = icon_file

        views, maps, _hotspots_by_dim = render_save_maps(
            info, unmined_exe, assets_dir, maps_dir, enable_web_map=not args.no_web_map
        )
        info["views"] = views
        info["maps"] = maps
        if info["id"] in existing_import_meta:
            ims, iat = existing_import_meta[info["id"]]
            info["imported_at_ms"] = ims
            if iat:
                info["imported_at"] = iat
        info.pop("region_dirs", None)
        results.append(info)

        real_p = [p["name"] for p in info["players"] if not p.get("is_bot", False)]
        bot_n = sum(1 for p in info["players"] if p.get("is_bot", False))
        print(
            f"  [ok] {info['level_name']} | 分类={info['auto_category']} | "
            f"真人={real_p[:5]} (+{bot_n}假人) | maps={len(maps)} | {time.time()-ts:.1f}s"
        )

    resolver.save()

    # Extract vanilla item/block icons for every item appearing across all parsed saves (including inside shulkers)
    item_ids = collect_item_ids(results)
    print(f"\n=== Extracting icons for {len(item_ids)} unique item IDs ===")
    icon_report = extract_item_icons(PROJECT_ROOT, item_ids, icons_dir, force=args.force_icons)

    payload = {
        "mode": mode,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "saves_dir": str(saves_dir),
        "icons": icon_report["available"],
        "saves": results,
    }
    apply_overrides_to_payload(payload, config, overrides)
    write_dist_files(PROJECT_ROOT, payload)
    if mode == "all":
        pruned = prune_orphan_dist_dirs(PROJECT_ROOT, {s["id"] for s in results})
        if pruned:
            print(f"[cleanup] Removed {len(pruned)} orphan dist dirs: {pruned}")
    print(f"\n[done] Built {dist_dir / 'index.html'} in {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
