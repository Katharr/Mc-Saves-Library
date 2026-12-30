"""Unified read-only Minecraft save parser covering MC 26.2+, 1.16–1.21.10 Anvil, and 2011 Beta McRegion."""

from __future__ import annotations
import json
import os
import re
import struct
import uuid as uuid_mod
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import nbtlib

from item_catalog import enchant_display, extract_text_component, item_display_name, normalize_item_id

CST = timezone(timedelta(hours=8))
STRICT_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
VALID_MC_NAME_RE = re.compile(r"^[A-Za-z0-9_]{3,16}$")

GAME_MODE_ZH = {
    0: "生存",
    1: "创造",
    2: "冒险",
    3: "旁观",
}

DIM_KEY_NORM = {
    "minecraft:overworld": "overworld",
    "0": "overworld",
    "overworld": "overworld",
    "minecraft:the_nether": "nether",
    "-1": "nether",
    "nether": "nether",
    "minecraft:the_end": "end",
    "1": "end",
    "end": "end",
}

DIM_ZH = {
    "overworld": "主世界",
    "nether": "下界",
    "end": "末地",
}


def int_array_to_uuid(arr: Any) -> str | None:
    try:
        vals = [int(x) for x in arr]
        if len(vals) != 4:
            return None
        b = struct.pack(">4i", *vals)
        return str(uuid_mod.UUID(bytes=b)).lower()
    except Exception:
        return None


def norm_dim(raw: Any) -> str:
    if raw is None:
        return "overworld"
    if isinstance(raw, (int,)) or type(raw).__name__ in ("Int", "Byte", "Short", "Long"):
        return DIM_KEY_NORM.get(str(int(raw)), str(int(raw)))
    s = str(raw).strip().lower()
    if s.startswith("int(") and s.endswith(")"):
        s = s[4:-1]
    return DIM_KEY_NORM.get(s, s.split(":")[-1])


def format_ts_ms(ms: int | None) -> str:
    if not ms or ms <= 0:
        return ""
    try:
        dt = datetime.fromtimestamp(ms / 1000.0, tz=CST)
        return dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def get_dir_size_bytes(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except OSError:
                pass
    return total


def detect_layout(save_path: Path) -> str:
    if (save_path / "dimensions" / "minecraft").is_dir() or (save_path / "players" / "data").is_dir():
        return "26.2+"
    reg = save_path / "region"
    if reg.is_dir() and any(reg.glob("*.mcr")):
        return "legacy_mcregion"
    return "anvil"


def get_dimension_region_dirs(save_path: Path, layout: str) -> dict[str, Path]:
    dirs: dict[str, Path] = {}
    if layout == "26.2+":
        mapping = {
            "overworld": save_path / "dimensions" / "minecraft" / "overworld" / "region",
            "nether": save_path / "dimensions" / "minecraft" / "the_nether" / "region",
            "end": save_path / "dimensions" / "minecraft" / "the_end" / "region",
        }
    else:
        mapping = {
            "overworld": save_path / "region",
            "nether": save_path / "DIM-1" / "region",
            "end": save_path / "DIM1" / "region",
        }
    for dim, p in mapping.items():
        if p.is_dir():
            dirs[dim] = p
    return dirs


def summarize_dimensions(region_dirs: dict[str, Path]) -> dict[str, dict]:
    out = {}
    for dim, rdir in region_dirs.items():
        files = [f for f in rdir.iterdir() if f.is_file() and f.suffix in (".mca", ".mcr")]
        non_empty = [f for f in files if f.stat().st_size > 0]
        total_bytes = sum(f.stat().st_size for f in non_empty)
        out[dim] = {
            "label": DIM_ZH.get(dim, dim),
            "region_files_total": len(files),
            "region_files_non_empty": len(non_empty),
            "size_mb": round(total_bytes / (1024 * 1024), 2),
        }
    return out


def parse_item(raw: Any) -> dict | None:
    if not isinstance(raw, dict):
        return None
    raw_id = raw.get("id")
    if raw_id is None:
        return None
    item_id = normalize_item_id(raw_id)
    count = int(raw.get("count", raw.get("Count", 1)))
    slot = int(raw["Slot"]) if "Slot" in raw else None

    custom_name = ""
    extra_author = ""
    extra_profile_name = ""
    enchants: list[str] = []
    container_items: list[dict] = []

    # 1.20.5+ Data Components (including 1.21.5+ flat enchantments)
    comps = raw.get("components")
    if isinstance(comps, dict):
        if "minecraft:custom_name" in comps:
            custom_name = extract_text_component(comps["minecraft:custom_name"])
        if "minecraft:written_book_content" in comps:
            wbc = comps["minecraft:written_book_content"]
            if isinstance(wbc, dict) and wbc.get("author"):
                extra_author = str(wbc["author"]).strip()
        if "minecraft:profile" in comps:
            prof = comps["minecraft:profile"]
            if isinstance(prof, dict) and prof.get("name"):
                extra_profile_name = str(prof["name"]).strip()
            elif isinstance(prof, str) and prof.strip():
                extra_profile_name = prof.strip()
        if "minecraft:enchantments" in comps:
            ec = comps["minecraft:enchantments"]
            if isinstance(ec, dict):
                levels = ec.get("levels", ec)
                if isinstance(levels, dict):
                    for k, v in levels.items():
                        if k == "show_in_tooltip":
                            continue
                        try:
                            enchants.append(enchant_display(str(k), int(v)))
                        except Exception:
                            pass
        if "minecraft:stored_enchantments" in comps:
            ec = comps["minecraft:stored_enchantments"]
            if isinstance(ec, dict):
                levels = ec.get("levels", ec)
                if isinstance(levels, dict):
                    for k, v in levels.items():
                        if k == "show_in_tooltip":
                            continue
                        try:
                            enchants.append(enchant_display(str(k), int(v)))
                        except Exception:
                            pass
        if "minecraft:container" in comps:
            cont = comps["minecraft:container"]
            if isinstance(cont, list):
                for entry in cont:
                    if isinstance(entry, dict) and "item" in entry:
                        sub = parse_item(entry["item"])
                        if sub:
                            if "slot" in entry:
                                try:
                                    sub["slot"] = int(entry["slot"])
                                except Exception:
                                    pass
                            container_items.append(sub)
        if "minecraft:bundle_contents" in comps:
            bc = comps["minecraft:bundle_contents"]
            if isinstance(bc, list):
                for idx, entry in enumerate(bc):
                    sub = parse_item(entry)
                    if sub:
                        if sub.get("slot") is None:
                            sub["slot"] = idx
                        container_items.append(sub)

    # 1.16–1.20.4 NBT tag compound
    tag = raw.get("tag")
    if isinstance(tag, dict):
        disp = tag.get("display")
        if isinstance(disp, dict) and "Name" in disp and not custom_name:
            custom_name = extract_text_component(disp["Name"])
        if not extra_author and tag.get("author"):
            extra_author = str(tag["author"]).strip()
        if not extra_profile_name and "SkullOwner" in tag:
            so = tag["SkullOwner"]
            if isinstance(so, dict) and so.get("Name"):
                extra_profile_name = str(so["Name"]).strip()
            elif isinstance(so, str) and so.strip():
                extra_profile_name = so.strip()
        for ek in ("Enchantments", "StoredEnchantments"):
            elist = tag.get(ek)
            if isinstance(elist, list):
                for e in elist:
                    if isinstance(e, dict) and "id" in e:
                        try:
                            enchants.append(enchant_display(str(e["id"]), int(e.get("lvl", 1))))
                        except Exception:
                            pass
        bet = tag.get("BlockEntityTag")
        if isinstance(bet, dict) and isinstance(bet.get("Items"), list):
            for entry in bet["Items"]:
                sub = parse_item(entry)
                if sub:
                    container_items.append(sub)

    display_name = item_display_name(item_id)
    is_shulker = "shulker_box" in item_id

    result: dict[str, Any] = {
        "id": item_id,
        "name": display_name,
        "count": count,
    }
    if slot is not None:
        result["slot"] = slot
    if custom_name:
        result["custom_name"] = custom_name
    if extra_author:
        result["author"] = extra_author
    if extra_profile_name:
        result["profile_name"] = extra_profile_name
    if enchants:
        result["enchants"] = enchants
    if container_items:
        container_items.sort(key=lambda x: x.get("slot", 999))
    if is_shulker:
        result["is_shulker"] = True
        if container_items:
            # Summarize grouped counts inside shulker box
            agg: dict[str, int] = {}
            for ci in container_items:
                label = ci.get("custom_name") or ci["name"]
                agg[label] = agg.get(label, 0) + ci["count"]
            top = sorted(agg.items(), key=lambda kv: kv[1], reverse=True)
            result["container_slots"] = len(container_items)
            result["container_items"] = container_items
            result["container_summary"] = [
                {"name": k, "count": v} for k, v in top[:12]
            ]
    elif container_items:
        agg = {}
        for ci in container_items:
            agg[ci["name"]] = agg.get(ci["name"], 0) + ci["count"]
        result["container_slots"] = len(container_items)
        result["container_items"] = container_items
        result["container_summary"] = [
            {"name": k, "count": v} for k, v in sorted(agg.items(), key=lambda kv: kv[1], reverse=True)[:8]
        ]
    return result


NOTABLE_PRIORITY = [
    "netherite_", "elytra", "totem_of_undying", "beacon", "nether_star", "heavy_core",
    "mace", "trident", "enchanted_golden_apple", "dragon_egg", "shulker_box",
    "diamond_", "firework_rocket", "golden_apple", "ender_chest", "ender_pearl",
    "golden_carrot", "lava_bucket", "water_bucket", "ice", "oak_sapling",
]


def summarize_highlights(items: list[dict], limit: int = 8) -> list[dict]:
    if not items:
        return []
    def score(it: dict) -> tuple[int, int, int]:
        iid = it["id"]
        pri = 0
        for idx, pat in enumerate(NOTABLE_PRIORITY):
            if pat in iid:
                pri = 100 - idx
                break
        if it.get("enchants"):
            pri += 25
        if it.get("container_slots"):
            pri += 15
        if it.get("custom_name"):
            pri += 10
        return (pri, it["count"], len(it.get("enchants", [])))

    ranked = sorted(items, key=score, reverse=True)
    return ranked[:limit]


def parse_player_compound(p: Any, uid: str, stats_path: Path | None, adv_path: Path | None) -> dict:
    dim = norm_dim(p.get("Dimension"))
    pos_raw = p.get("Pos", [])
    pos = [round(float(x)) for x in pos_raw] if len(pos_raw) == 3 else None

    respawn = None
    if isinstance(p.get("respawn"), dict):
        rp = p["respawn"]
        rpos = [int(x) for x in rp.get("pos", [])] if len(rp.get("pos", [])) == 3 else None
        rdim = norm_dim(rp.get("dimension", "overworld"))
        if rpos:
            respawn = {"dimension": rdim, "dim_label": DIM_ZH.get(rdim, rdim), "pos": rpos}
    elif "SpawnX" in p and "SpawnY" in p and "SpawnZ" in p:
        rpos = [int(p["SpawnX"]), int(p["SpawnY"]), int(p["SpawnZ"])]
        rdim = norm_dim(p.get("SpawnDimension", "overworld"))
        respawn = {"dimension": rdim, "dim_label": DIM_ZH.get(rdim, rdim), "pos": rpos}

    equipment: dict[str, dict] = {}
    # 1.21.5+ equipment compound
    eq_raw = p.get("equipment")
    if isinstance(eq_raw, dict):
        for slot_key in ("head", "chest", "legs", "feet", "offhand"):
            if slot_key in eq_raw:
                parsed = parse_item(eq_raw[slot_key])
                if parsed:
                    equipment[slot_key] = parsed

    inventory: list[dict] = []
    legacy_eq_map = {103: "head", 102: "chest", 101: "legs", 100: "feet", -106: "offhand"}
    for raw_it in p.get("Inventory", []):
        parsed = parse_item(raw_it)
        if not parsed:
            continue
        slot = parsed.get("slot")
        if slot in legacy_eq_map:
            equipment.setdefault(legacy_eq_map[slot], parsed)
        else:
            inventory.append(parsed)
    inventory.sort(key=lambda x: x.get("slot", 999))

    ender_chest: list[dict] = []
    for raw_it in p.get("EnderItems", []):
        parsed = parse_item(raw_it)
        if parsed:
            ender_chest.append(parsed)
    ender_chest.sort(key=lambda x: x.get("slot", 999))

    shulker_count = sum(1 for it in inventory + ender_chest if it.get("is_shulker"))

    # Stats JSON
    stats = {"play_time_hours": 0.0, "deaths": 0, "mob_kills": 0, "walk_km": 0.0}
    if stats_path and stats_path.is_file():
        try:
            sd = json.loads(stats_path.read_text(encoding="utf-8"))
            st = sd.get("stats", sd)
            custom = st.get("minecraft:custom", st)
            ticks = int(custom.get("minecraft:play_time", custom.get("minecraft:play_one_minute", 0)))
            stats["play_time_hours"] = round(ticks / 72000.0, 2)
            stats["deaths"] = int(custom.get("minecraft:deaths", 0))
            stats["mob_kills"] = int(custom.get("minecraft:mob_kills", 0))
            cm = int(custom.get("minecraft:walk_one_cm", 0)) + int(custom.get("minecraft:sprint_one_cm", 0))
            stats["walk_km"] = round(cm / 100000.0, 1)
        except Exception:
            pass

    advancements_done = 0
    if adv_path and adv_path.is_file():
        try:
            ad = json.loads(adv_path.read_text(encoding="utf-8"))
            advancements_done = sum(1 for k, v in ad.items() if isinstance(v, dict) and v.get("done") is True)
        except Exception:
            pass

    gm_raw = int(p["playerGameType"]) if "playerGameType" in p else None

    return {
        "uuid": uid,
        "dimension": dim,
        "dim_label": DIM_ZH.get(dim, dim),
        "pos": pos,
        "respawn": respawn,
        "health": round(float(p.get("Health", 0)), 1),
        "food": int(p.get("foodLevel", 0)),
        "xp_level": int(p.get("XpLevel", 0)),
        "game_mode": GAME_MODE_ZH.get(gm_raw, "") if gm_raw is not None else "",
        "stats": stats,
        "advancements_done": advancements_done,
        "equipment": equipment,
        "inventory": inventory,
        "inventory_highlights": summarize_highlights(inventory, 8),
        "ender_chest": ender_chest,
        "ender_highlights": summarize_highlights(ender_chest, 8),
        "shulker_count": shulker_count,
        "total_items": len(equipment) + len(inventory) + len(ender_chest),
    }


def read_readme(save_path: Path) -> str:
    p = save_path / "readme.txt"
    if not p.is_file():
        return ""
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(enc).strip()
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace").strip()


def read_gca_files(save_path: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for fn in ("loc.gca.json", "todo.gca.json", "wlist.gca.json", "bot.gca.json", "fake_player.gca.json", "welcome.gca.json"):
        p = save_path / fn
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if data:
                out[fn] = data
        except Exception:
            pass
    return out


def extract_gca_player_names(gca: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for key in ("wlist.gca.json", "bot.gca.json", "fake_player.gca.json"):
        obj = gca.get(key)
        if isinstance(obj, dict):
            for k in obj.keys():
                if isinstance(k, str) and re.fullmatch(r"[A-Za-z0-9_]{3,20}", k):
                    names.append(k)
        elif isinstance(obj, list):
            for k in obj:
                if isinstance(k, str) and re.fullmatch(r"[A-Za-z0-9_]{3,20}", k):
                    names.append(k)
    return names


def extract_world_candidate_names(save_path: Path, players: list[dict], gca: dict[str, Any]) -> list[str]:
    names: set[str] = set(extract_gca_player_names(gca))

    def add_name(val: Any) -> None:
        s = str(val or "").strip()
        if VALID_MC_NAME_RE.match(s) and not s.isdigit():
            names.add(s)

    # Harvest scoreboard player names & team members
    sb_path = save_path / "data" / "scoreboard.dat"
    if sb_path.is_file():
        try:
            sb = nbtlib.load(sb_path)
            data = sb.get("data", {})
            for entry in data.get("PlayerScores", []) or []:
                if isinstance(entry, dict):
                    add_name(entry.get("Name"))
            for team in data.get("Teams", []) or []:
                if isinstance(team, dict):
                    for member in team.get("Players", []) or []:
                        add_name(member)
        except Exception:
            pass

    # Harvest written book authors & player head profile names from inventories/ender chests/shulkers
    def walk_item(it: dict | None) -> None:
        if not isinstance(it, dict):
            return
        if it.get("author"):
            add_name(it["author"])
        if it.get("profile_name"):
            add_name(it["profile_name"])
        for sub in it.get("container_items", []) or []:
            walk_item(sub)

    for p in players:
        for eq in (p.get("equipment") or {}).values():
            walk_item(eq)
        for it in p.get("inventory", []) or []:
            walk_item(it)
        for it in p.get("ender_chest", []) or []:
            walk_item(it)

    return sorted(names)


def parse_save(save_path: Path) -> dict:
    save_id = save_path.name
    m = re.match(r"^(\d+)_", save_id)
    index_str = m.group(1) if m else "??"

    layout = detect_layout(save_path)
    level_file = save_path / "level.dat"
    lv_root = nbtlib.load(level_file)
    data = lv_root["Data"]

    level_name = str(data.get("LevelName", save_id))
    data_version = int(data.get("DataVersion", 0)) if "DataVersion" in data else None

    if "Version" in data and isinstance(data["Version"], dict):
        mc_version = str(data["Version"].get("Name", "未知"))
    elif int(data.get("version", 0)) == 19132:
        mc_version = "Beta 1.8 / 经典"
    else:
        mc_version = "未知"

    # Game mode & hardcore
    gm_code = int(data.get("GameType", 0))
    hardcore = False
    if "difficulty_settings" in data and isinstance(data["difficulty_settings"], dict):
        hardcore = bool(int(data["difficulty_settings"].get("hardcore", 0)))
    elif "hardcore" in data:
        hardcore = bool(int(data.get("hardcore", 0)))
    game_mode = "极限" if hardcore else GAME_MODE_ZH.get(gm_code, "未知")

    # Seed (26.2 external file, 1.16+ WorldGenSettings, legacy RandomSeed)
    seed: str = ""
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

    # Playtime from world ticks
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
    last_played_iso = format_ts_ms(last_played_ms)

    # Spawn point
    spawn: dict[str, Any] = {"dimension": "overworld", "pos": [0, 64, 0]}
    if "spawn" in data and isinstance(data["spawn"], dict):
        sp = data["spawn"]
        spos = [int(x) for x in sp.get("pos", [0, 64, 0])]
        spawn = {"dimension": norm_dim(sp.get("dimension", "overworld")), "pos": spos}
    elif "SpawnX" in data:
        spawn = {
            "dimension": "overworld",
            "pos": [int(data.get("SpawnX", 0)), int(data.get("SpawnY", 64)), int(data.get("SpawnZ", 0))],
        }

    # Directories for players / stats / advancements
    if layout == "26.2+":
        pdata_dir = save_path / "players" / "data"
        stats_dir = save_path / "players" / "stats"
        adv_dir = save_path / "players" / "advancements"
    else:
        pdata_dir = save_path / "playerdata"
        stats_dir = save_path / "stats"
        adv_dir = save_path / "advancements"

    single_uuid = None
    if "singleplayer_uuid" in data:
        single_uuid = int_array_to_uuid(data["singleplayer_uuid"])

    players_by_uuid: dict[str, dict] = {}
    if pdata_dir.is_dir():
        for pf in sorted(pdata_dir.iterdir()):
            if not pf.is_file() or pf.suffix.lower() != ".dat":
                continue
            uid = pf.stem.lower()
            if not STRICT_UUID_RE.match(uid):
                continue
            try:
                p_nbt = nbtlib.load(pf)
                sp = stats_dir / f"{uid}.json" if stats_dir.is_dir() else None
                ap = adv_dir / f"{uid}.json" if adv_dir.is_dir() else None
                players_by_uuid[uid] = parse_player_compound(p_nbt, uid, sp, ap)
            except Exception as e:
                players_by_uuid[uid] = {
                    "uuid": uid,
                    "dimension": "overworld",
                    "dim_label": "主世界",
                    "pos": None,
                    "error": str(e),
                    "stats": {"play_time_hours": 0.0, "deaths": 0, "mob_kills": 0, "walk_km": 0.0},
                    "equipment": {},
                    "inventory": [],
                    "inventory_highlights": [],
                    "ender_chest": [],
                    "ender_highlights": [],
                    "shulker_count": 0,
                    "total_items": 0,
                }

    # Fallback: Data.Player inside level.dat (classic singleplayer / 2011 SkyBlock)
    if "Player" in data and isinstance(data["Player"], dict):
        pl = data["Player"]
        p_uid = int_array_to_uuid(pl["UUID"]) if "UUID" in pl else (single_uuid or "local-player")
        if p_uid not in players_by_uuid:
            sp = stats_dir / f"{p_uid}.json" if stats_dir.is_dir() and p_uid != "local-player" else None
            ap = adv_dir / f"{p_uid}.json" if adv_dir.is_dir() and p_uid != "local-player" else None
            players_by_uuid[p_uid] = parse_player_compound(pl, p_uid, sp, ap)

    region_dirs = get_dimension_region_dirs(save_path, layout)
    dimensions_summary = summarize_dimensions(region_dirs)
    size_bytes = get_dir_size_bytes(save_path)
    readme = read_readme(save_path)
    gca = read_gca_files(save_path)

    return {
        "id": save_id,
        "index": index_str,
        "path": str(save_path),
        "level_name": level_name,
        "mc_version": mc_version,
        "data_version": data_version,
        "layout": layout,
        "game_mode": game_mode,
        "hardcore": hardcore,
        "seed": seed,
        "playtime_hours": playtime_hours,
        "last_played_ms": last_played_ms,
        "last_played": last_played_iso,
        "spawn": spawn,
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 1),
        "has_icon": (save_path / "icon.png").is_file(),
        "dimensions": dimensions_summary,
        "region_dirs": {k: str(v) for k, v in region_dirs.items()},
        "players": list(players_by_uuid.values()),
        "readme": readme,
        "gca": gca,
        "gca_player_names": extract_world_candidate_names(save_path, list(players_by_uuid.values()), gca),
    }
