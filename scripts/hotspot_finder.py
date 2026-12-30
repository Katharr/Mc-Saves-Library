"""Fast read-only region hotspot scanner (.mca) with base-vs-farm weighting, surface Y lookup, and Beta .mcr renderer."""

from __future__ import annotations
import gzip
import io
import math
import re
import struct
import zlib
from pathlib import Path
from typing import Any

import nbtlib
import numpy as np
from PIL import Image, ImageDraw

REGION_RE = re.compile(r"^r\.(-?\d+)\.(-?\d+)\.(mca|mcr)$")

# Block entities strongly indicative of a living main base rather than a pure AFK hopper farm
BASE_BE_WEIGHTS: dict[str, float] = {
    "bed": 90.0,
    "beacon": 160.0,
    "enchanting_table": 120.0,
    "ender_chest": 100.0,
    "respawn_anchor": 80.0,
    "brewing_stand": 65.0,
    "campfire": 50.0,
    "lectern": 55.0,
    "bell": 75.0,
    "jukebox": 55.0,
    "blast_furnace": 40.0,
    "smoker": 40.0,
    "furnace": 30.0,
    "barrel": 25.0,
    "chest": 22.0,
    "trapped_chest": 22.0,
    "shulker_box": 35.0,
    "sign": 25.0,
    "hanging_sign": 30.0,
    "crafter": 28.0,
    "banner": 30.0,
    "flower_pot": 25.0,
    "decorated_pot": 25.0,
    "skull": 35.0,
}


def _parse_region_coords(path: Path) -> tuple[int, int] | None:
    m = REGION_RE.match(path.name)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def _read_chunk_bytes_from_fp(fp, locs: bytes, index: int) -> bytes | None:
    offset = int.from_bytes(locs[index * 4 : index * 4 + 3], "big")
    sectors = locs[index * 4 + 3]
    if offset == 0 or sectors == 0:
        return None
    fp.seek(offset * 4096)
    header = fp.read(5)
    if len(header) < 5:
        return None
    length = struct.unpack(">I", header[:4])[0]
    ctype = header[4]
    if length <= 1 or length > sectors * 4096:
        return None
    payload = fp.read(length - 1)
    try:
        if ctype == 1:
            return gzip.decompress(payload)
        elif ctype == 2:
            return zlib.decompress(payload)
        elif ctype == 3:
            return payload
    except Exception:
        return None
    return None


def _parse_nbt_bytes(raw: bytes) -> Any:
    return nbtlib.File.parse(io.BytesIO(raw))


def _score_block_entities(be_list: Any) -> tuple[float, int, int, int, list[str]]:
    """Return (weighted_score, total_be, base_be_count, hopper_count, top_types)."""
    if not isinstance(be_list, list) or not be_list:
        return 0.0, 0, 0, 0, []

    counts: dict[str, int] = {}
    for entry in be_list:
        if not isinstance(entry, dict):
            continue
        raw_id = str(entry.get("id", "")).lower().split(":")[-1]
        if not raw_id:
            continue
        counts[raw_id] = counts.get(raw_id, 0) + 1

    total = sum(counts.values())
    hoppers = counts.get("hopper", 0)
    base_score = 0.0
    base_count = 0
    for k, c in counts.items():
        if k == "hopper":
            # Cap hopper spam so a 500-hopper AFK mob farm doesn't drown out the real main base
            base_score += min(c, 10) * 6.0
        else:
            w = BASE_BE_WEIGHTS.get(k, 14.0)
            # Diminishing returns per identical type (e.g. giant storage room chests)
            eff = min(c, 12) + max(0, c - 12) * 0.25
            base_score += eff * w
            if k in BASE_BE_WEIGHTS:
                base_count += c

    unique_types = len(counts)
    variety_bonus = unique_types * 35.0
    score = base_score + variety_bonus
    top_types = [k for k, _ in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:4]]
    return score, total, base_count, hoppers, top_types


def find_dimension_hotspots(
    region_dir: Path,
    anchor_coords: list[tuple[int, int, str, int]],
    max_regions_to_scan: int = 45,
    cluster_radius: int = 400,
    max_hotspots: int = 5,
) -> dict:
    """Scan .mca files (skipping 0-byte ones) to find top living/build clusters.

    anchor_coords: list of (x, z, label, priority_bonus)
    """
    if not region_dir.is_dir():
        return {"hotspots": [], "bounds": None}

    non_empty = []
    for f in region_dir.iterdir():
        if f.is_file() and f.suffix == ".mca":
            sz = f.stat().st_size
            rc = _parse_region_coords(f)
            if sz > 0 and rc is not None:
                non_empty.append((f, sz, rc[0], rc[1]))

    if not non_empty:
        return {"hotspots": [], "bounds": None}

    min_rx = min(x[2] for x in non_empty)
    max_rx = max(x[2] for x in non_empty)
    min_rz = min(x[3] for x in non_empty)
    max_rz = max(x[3] for x in non_empty)
    bounds = {
        "min_rx": min_rx, "max_rx": max_rx, "min_rz": min_rz, "max_rz": max_rz,
        "min_x": min_rx * 512, "max_x": (max_rx + 1) * 512,
        "min_z": min_rz * 512, "max_z": (max_rz + 1) * 512,
        "non_empty_regions": len(non_empty),
    }

    anchor_regions = {(ax // 512, az // 512) for ax, az, _, _ in anchor_coords}
    if len(non_empty) <= 80:
        selected = non_empty
    else:
        by_size = sorted(non_empty, key=lambda x: x[1], reverse=True)
        chosen_set = {(x[2], x[3]) for x in by_size[:max_regions_to_scan]} | anchor_regions
        selected = [x for x in non_empty if (x[2], x[3]) in chosen_set]

    # (bx, bz, score, total_be, base_be, hoppers, inhab_min)
    chunk_points: list[tuple[int, int, float, int, int, int, float]] = []
    for fpath, _, rx, rz in selected:
        try:
            with open(fpath, "rb") as fp:
                locs = fp.read(4096)
                if len(locs) < 4096:
                    continue
                for idx in range(1024):
                    sectors = locs[idx * 4 + 3]
                    if sectors == 0:
                        continue
                    if len(non_empty) > 80 and sectors < 2 and (idx % 2 == 1):
                        continue
                    raw = _read_chunk_bytes_from_fp(fp, locs, idx)
                    if not raw:
                        continue
                    try:
                        nbt = _parse_nbt_bytes(raw)
                    except Exception:
                        continue
                    root = nbt.get("Level", nbt) if isinstance(nbt, dict) else {}
                    inhab_ticks = int(root.get("InhabitedTime", 0))
                    be = root.get("block_entities", root.get("TileEntities", []))
                    be_score, total_be, base_be, hoppers, _ = _score_block_entities(be)
                    inhab_min = inhab_ticks / 1200.0
                    cx_local = idx % 32
                    cz_local = idx // 32
                    bx = rx * 512 + cx_local * 16 + 8
                    bz = rz * 512 + cz_local * 16 + 8

                    # Check anchor proximity (respawn bed / world spawn / player offline pos)
                    best_bonus = 0
                    near_anchor = False
                    for ax, az, _, pri in anchor_coords:
                        if abs(bx - ax) <= 128 and abs(bz - az) <= 128:
                            best_bonus = max(best_bonus, pri)
                            near_anchor = True

                    # Filter out unvisited natural structures (Trial Chambers, Mansions, Shipwrecks, Ruins)
                    if inhab_min < 2.0 and not near_anchor:
                        continue
                    if inhab_min < 0.1 and total_be == 0 and not near_anchor:
                        continue

                    # Cap raw AFK time so standing 200h at a farm doesn't drown out a bustling town
                    inhab_score = min(inhab_min, 300.0) * 1.1
                    score = be_score + inhab_score + best_bonus
                    # Boost chunks that genuinely have BOTH meaningful player time AND base blocks
                    if inhab_min >= 15.0 and base_be >= 5:
                        score += 220.0
                    chunk_points.append((bx, bz, score, total_be, base_be, hoppers, inhab_min))
        except Exception:
            continue

    hotspots: list[dict] = []
    chunk_points.sort(key=lambda t: t[2], reverse=True)
    used: list[tuple[int, int]] = []
    for bx, bz, sc, total_be, base_be, hoppers, inhab_m in chunk_points:
        if any(math.hypot(bx - ux, bz - uz) < cluster_radius for ux, uz in used):
            continue
        # Refine center tightly (48-block radius) so camera stays locked on the actual build/base
        tight = [p for p in chunk_points if math.hypot(p[0] - bx, p[1] - bz) <= 48]
        nearby = [p for p in chunk_points if math.hypot(p[0] - bx, p[1] - bz) <= 192]
        tw = sum(p[2] for p in tight)
        cx = int(round(sum(p[0] * p[2] for p in tight) / tw)) if tw > 0 else bx
        cz = int(round(sum(p[1] * p[2] for p in tight) / tw)) if tw > 0 else bz
        sum_be = sum(p[3] for p in nearby)
        sum_base_be = sum(p[4] for p in nearby)
        sum_hoppers = sum(p[5] for p in nearby)
        wsum = sum(p[2] for p in nearby)
        max_inhab_h = max(p[6] for p in nearby) / 60.0

        matched_anchors = [lbl for ax, az, lbl, _ in anchor_coords if math.hypot(ax - cx, az - cz) <= 256]
        tag = f"热点 {len(hotspots) + 1}"

        reason_parts = []
        if matched_anchors:
            reason_parts.append(f"靠近 {', '.join(matched_anchors[:2])}")
        if sum_be > 0:
            reason_parts.append(f"方块实体 {sum_be} (基地类 {sum_base_be} / 漏斗 {sum_hoppers})")
        if max_inhab_h >= 0.1:
            reason_parts.append(f"最高停留 {max_inhab_h:.1f}h")

        hotspots.append({
            "center": [cx, cz],
            "score": round(wsum, 1),
            "tag": tag,
            "block_entities": sum_be,
            "base_be": sum_base_be,
            "hoppers": sum_hoppers,
            "max_inhabited_hours": round(max_inhab_h, 2),
            "reason": " · ".join(reason_parts),
        })
        used.append((cx, cz))
        if len(hotspots) >= max_hotspots:
            break

    # Ensure high-priority anchors (world spawn, real player beds) aren't missed if slots remain
    for ax, az, lbl, pri in sorted(anchor_coords, key=lambda a: a[3], reverse=True):
        if len(hotspots) >= max_hotspots:
            break
        if pri < 200:
            continue
        if any(math.hypot(ax - ux, az - uz) < cluster_radius for ux, uz in used):
            continue
        hotspots.append({
            "center": [int(ax), int(az)],
            "score": float(pri),
            "tag": f"热点 {len(hotspots) + 1}",
            "block_entities": 0,
            "base_be": 0,
            "hoppers": 0,
            "max_inhabited_hours": 0.0,
            "reason": f"锚点位置: {lbl}",
        })
        used.append((int(ax), int(az)))

    if not hotspots and anchor_coords:
        ax, az, lbl, _ = anchor_coords[0]
        hotspots.append({
            "center": [int(ax), int(az)],
            "score": 0.0,
            "tag": f"热点 {len(hotspots) + 1}",
            "block_entities": 0,
            "base_be": 0,
            "hoppers": 0,
            "max_inhabited_hours": 0.0,
            "reason": f"锚点位置: {lbl}",
        })

    return {"hotspots": hotspots, "bounds": bounds}


NETHER_ROOF_NATURAL_BLOCKS = {
    "minecraft:air",
    "minecraft:cave_air",
    "minecraft:void_air",
    "minecraft:brown_mushroom",
    "minecraft:red_mushroom",
    "minecraft:bedrock",
}


def find_nether_roof_hotspots(
    region_dir: Path,
    anchor_coords: list[tuple[int, int, str, int]],
    max_hotspots: int = 3,
    cluster_radius: int = 300,
) -> dict:
    """Scan nether .mca files for real player-built structures on/above the bedrock roof (Y >= 128)."""
    if not region_dir.is_dir():
        return {"has_roof_builds": False, "roof_chunks": 0, "roof_be": 0, "hotspots": [], "bounds": None}

    non_empty = []
    for f in region_dir.iterdir():
        if f.is_file() and f.suffix == ".mca":
            sz = f.stat().st_size
            rc = _parse_region_coords(f)
            if sz > 0 and rc is not None:
                non_empty.append((f, sz, rc[0], rc[1]))

    if not non_empty:
        return {"has_roof_builds": False, "roof_chunks": 0, "roof_be": 0, "hotspots": [], "bounds": None}

    min_rx = min(x[2] for x in non_empty)
    max_rx = max(x[2] for x in non_empty)
    min_rz = min(x[3] for x in non_empty)
    max_rz = max(x[3] for x in non_empty)
    bounds = {
        "min_rx": min_rx, "max_rx": max_rx, "min_rz": min_rz, "max_rz": max_rz,
        "min_x": min_rx * 512, "max_x": (max_rx + 1) * 512,
        "min_z": min_rz * 512, "max_z": (max_rz + 1) * 512,
        "non_empty_regions": len(non_empty),
    }

    anchor_regions = {(ax // 512, az // 512) for ax, az, _, _ in anchor_coords}
    if len(non_empty) <= 80:
        selected = non_empty
    else:
        by_size = sorted(non_empty, key=lambda x: x[1], reverse=True)
        chosen_set = {(x[2], x[3]) for x in by_size[:60]} | anchor_regions
        selected = [x for x in non_empty if (x[2], x[3]) in chosen_set]

    # (bx, bz, score, roof_be, n_types, sample_types, inhab_min)
    chunk_points: list[tuple[int, int, float, int, int, list[str], float]] = []
    total_roof_be = 0

    for fpath, _, rx, rz in selected:
        try:
            with open(fpath, "rb") as fp:
                locs = fp.read(4096)
                if len(locs) < 4096:
                    continue
                for idx in range(1024):
                    if locs[idx * 4 + 3] == 0:
                        continue
                    raw = _read_chunk_bytes_from_fp(fp, locs, idx)
                    if not raw:
                        continue
                    try:
                        nbt = _parse_nbt_bytes(raw)
                    except Exception:
                        continue
                    root = nbt.get("Level", nbt) if isinstance(nbt, dict) else {}
                    sections = root.get("sections", root.get("Sections", []))
                    manmade_types: set[str] = set()
                    roof_sec_cnt = 0
                    for sec in sections:
                        if not isinstance(sec, dict) or "Y" not in sec:
                            continue
                        if int(sec["Y"]) < 8:
                            continue
                        bs = sec.get("block_states")
                        pal = bs.get("palette", []) if isinstance(bs, dict) else sec.get("Palette", [])
                        sec_has = False
                        for entry in pal:
                            if not isinstance(entry, dict):
                                continue
                            name = str(entry.get("Name", "")).lower()
                            if name and name not in NETHER_ROOF_NATURAL_BLOCKS:
                                manmade_types.add(name.split(":")[-1])
                                sec_has = True
                        if sec_has:
                            roof_sec_cnt += 1

                    be_raw = root.get("block_entities", root.get("TileEntities", []))
                    roof_be_list = []
                    if isinstance(be_raw, list):
                        for e in be_raw:
                            if isinstance(e, dict) and "y" in e and int(e["y"]) >= 128:
                                roof_be_list.append(e)
                    be_score, roof_be, _, _, _ = _score_block_entities(roof_be_list)
                    total_roof_be += roof_be

                    if not manmade_types and roof_be == 0:
                        continue

                    inhab_min = int(root.get("InhabitedTime", 0)) / 1200.0
                    bx = rx * 512 + (idx % 32) * 16 + 8
                    bz = rz * 512 + (idx // 32) * 16 + 8
                    anchor_bonus = 0.0
                    for ax, az, _, pri in anchor_coords:
                        if abs(bx - ax) <= 128 and abs(bz - az) <= 128:
                            anchor_bonus = max(anchor_bonus, float(pri))
                    score = (
                        be_score
                        + len(manmade_types) * 28.0
                        + roof_sec_cnt * 15.0
                        + min(inhab_min, 180.0) * 0.4
                        + anchor_bonus
                    )
                    chunk_points.append((bx, bz, score, roof_be, len(manmade_types), sorted(manmade_types)[:4], inhab_min))
        except Exception:
            continue

    if not chunk_points:
        return {"has_roof_builds": False, "roof_chunks": 0, "roof_be": 0, "hotspots": [], "bounds": bounds}

    chunk_points.sort(key=lambda t: t[2], reverse=True)
    hotspots: list[dict] = []
    used: list[tuple[int, int]] = []
    for bx, bz, sc, rbe, n_types, sample_types, inhab_m in chunk_points:
        if any(math.hypot(bx - ux, bz - uz) < cluster_radius for ux, uz in used):
            continue
        tight = [p for p in chunk_points if math.hypot(p[0] - bx, p[1] - bz) <= 48]
        nearby = [p for p in chunk_points if math.hypot(p[0] - bx, p[1] - bz) <= 192]
        tw = sum(p[2] for p in tight)
        cx = int(round(sum(p[0] * p[2] for p in tight) / tw)) if tw > 0 else bx
        cz = int(round(sum(p[1] * p[2] for p in tight) / tw)) if tw > 0 else bz
        sum_be = sum(p[3] for p in nearby)
        wsum = sum(p[2] for p in nearby)
        max_inhab_h = max(p[6] for p in nearby) / 60.0
        merged_types: dict[str, int] = {}
        for p in nearby:
            for t in p[5]:
                merged_types[t] = merged_types.get(t, 0) + 1
        top_names = [k for k, _ in sorted(merged_types.items(), key=lambda kv: kv[1], reverse=True)[:4]]

        reason_parts = [f"屋顶建筑区块 {len(nearby)} 个"]
        if sum_be > 0:
            reason_parts.append(f"方块实体 {sum_be}")
        if top_names:
            reason_parts.append(f"方块: {', '.join(top_names)}")
        if max_inhab_h >= 0.1:
            reason_parts.append(f"最高停留 {max_inhab_h:.1f}h")

        hotspots.append({
            "center": [cx, cz],
            "score": round(wsum, 1),
            "tag": f"屋顶热点 {len(hotspots) + 1}",
            "surface_y": 128,
            "block_entities": sum_be,
            "base_be": sum_be,
            "hoppers": 0,
            "max_inhabited_hours": round(max_inhab_h, 2),
            "reason": " · ".join(reason_parts),
        })
        used.append((cx, cz))
        if len(hotspots) >= max_hotspots:
            break

    return {
        "has_roof_builds": True,
        "roof_chunks": len(chunk_points),
        "roof_be": total_roof_be,
        "hotspots": hotspots,
        "bounds": bounds,
    }


def estimate_surface_y(region_dir: Path, bx: int, bz: int, dimension: str = "overworld") -> int:
    """Estimate ground/structure top Y at (bx, bz) from chunk Heightmaps or section scan."""
    if dimension == "nether":
        return 128
    rx = bx // 512
    rz = bz // 512
    mca = region_dir / f"r.{rx}.{rz}.mca"
    if not mca.is_file() or mca.stat().st_size == 0:
        return 72

    cx_local = (bx >> 4) & 31
    cz_local = (bz >> 4) & 31
    idx = cz_local * 32 + cx_local
    try:
        with open(mca, "rb") as fp:
            locs = fp.read(4096)
            raw = _read_chunk_bytes_from_fp(fp, locs, idx)
        if not raw:
            return 72
        nbt = _parse_nbt_bytes(raw)
        root = nbt.get("Level", nbt)
        y_pos = int(root.get("yPos", -4)) * 16
        # Check MOTION_BLOCKING or WORLD_SURFACE heightmap (9 bits per column, 7 values per 64-bit long)
        hm = root.get("Heightmaps", {})
        for key in ("WORLD_SURFACE", "MOTION_BLOCKING", "OCEAN_FLOOR"):
            if key in hm:
                longs = [int(v) & 0xFFFFFFFFFFFFFFFF for v in hm[key]]
                if len(longs) >= 37:
                    samples = []
                    for lx in range(0, 16, 4):
                        for lz in range(0, 16, 4):
                            col_i = lz * 16 + lx
                            long_i = col_i // 7
                            bit_i = (col_i % 7) * 9
                            val = (longs[long_i] >> bit_i) & 0x1FF
                            if val > 0:
                                samples.append(val + y_pos)
                    if samples:
                        samples.sort()
                        return max(60, min(200, int(samples[len(samples) // 2])))
    except Exception:
        pass
    return 72


# Classic Beta block ID -> RGB color for 2011 McRegion (.mcr) top-down rendering
BETA_BLOCK_COLORS: dict[int, tuple[int, int, int]] = {
    1: (125, 125, 125), 2: (95, 159, 53), 3: (134, 96, 67), 4: (112, 112, 112),
    5: (162, 130, 78), 6: (64, 128, 32), 7: (60, 60, 60), 8: (52, 92, 200),
    9: (46, 84, 192), 10: (224, 96, 20), 11: (212, 86, 16), 12: (219, 211, 160),
    13: (136, 126, 126), 17: (102, 81, 50), 18: (56, 118, 36), 20: (190, 225, 235),
    24: (216, 203, 155), 35: (225, 225, 225), 43: (155, 155, 155), 44: (168, 168, 168),
    49: (32, 24, 48), 50: (255, 220, 80), 54: (170, 120, 48), 58: (150, 100, 56),
    59: (180, 165, 60), 60: (98, 66, 40), 61: (118, 118, 118), 78: (240, 245, 250),
    79: (135, 190, 250), 80: (245, 250, 255), 81: (26, 118, 42), 82: (160, 165, 180),
    83: (130, 186, 75), 85: (146, 112, 64), 86: (214, 126, 26), 87: (114, 52, 52),
    88: (86, 68, 56), 89: (238, 200, 100), 98: (122, 122, 122), 103: (116, 162, 42),
}


def render_legacy_mcr(region_dir: Path, out_png: Path, player_pos: list[int] | None = None) -> dict | None:
    """Render a crisp top-down map for 2011 Beta McRegion (.mcr) worlds (e.g. SkyBlock 1.1)."""
    if not region_dir.is_dir():
        return None
    mcr_files = [f for f in region_dir.iterdir() if f.is_file() and f.suffix == ".mcr" and f.stat().st_size > 0]
    if not mcr_files:
        return None

    columns: dict[tuple[int, int], tuple[int, int]] = {}
    for fpath in mcr_files:
        rc = _parse_region_coords(fpath)
        if not rc:
            continue
        rx, rz = rc
        with open(fpath, "rb") as fp:
            locs = fp.read(4096)
            if len(locs) < 4096:
                continue
            for idx in range(1024):
                raw = _read_chunk_bytes_from_fp(fp, locs, idx)
                if not raw:
                    continue
                try:
                    nbt = _parse_nbt_bytes(raw)
                except Exception:
                    continue
                lvl = nbt.get("Level")
                if not isinstance(lvl, dict) or "Blocks" not in lvl:
                    continue
                blocks = np.frombuffer(bytes(np.array(lvl["Blocks"], dtype=np.uint8)), dtype=np.uint8)
                if blocks.size != 32768:
                    continue
                arr = blocks.reshape((16, 16, 128))
                nonzero_xz = np.any(arr > 0, axis=2)
                xs, zs = np.where(nonzero_xz)
                if xs.size == 0:
                    continue
                cx = rx * 32 + (idx % 32)
                cz = rz * 32 + (idx // 32)
                for lx, lz in zip(xs.tolist(), zs.tolist()):
                    col = arr[lx, lz]
                    ys = np.where(col > 0)[0]
                    top_y = int(ys[-1])
                    columns[(cx * 16 + lx, cz * 16 + lz)] = (int(col[top_y]), top_y)

    if not columns:
        return None

    min_x = min(k[0] for k in columns)
    max_x = max(k[0] for k in columns)
    min_z = min(k[1] for k in columns)
    max_z = max(k[1] for k in columns)
    pad = 12
    x0, x1 = min_x - pad, max_x + pad
    z0, z1 = min_z - pad, max_z + pad
    w = x1 - x0 + 1
    h = z1 - z0 + 1

    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:, :] = (17, 24, 39)
    for gx in range(0, w, 16):
        img[:, gx] = (28, 38, 58)
    for gz in range(0, h, 16):
        img[gz, :] = (28, 38, 58)

    for (bx, bz), (bid, by) in columns.items():
        px = bx - x0
        pz = bz - z0
        base = BETA_BLOCK_COLORS.get(bid, (170, 170, 190))
        slope = 0
        nb_n = columns.get((bx, bz - 1))
        nb_w = columns.get((bx - 1, bz))
        if nb_n is not None:
            slope += 1 if by > nb_n[1] else (-1 if by < nb_n[1] else 0)
        if nb_w is not None:
            slope += 1 if by > nb_w[1] else (-1 if by < nb_w[1] else 0)
        factor = max(0.65, min(1.3, 0.92 + (by - 60) * 0.008 + slope * 0.12))
        img[pz, px] = tuple(max(0, min(255, int(c * factor))) for c in base)

    pil = Image.fromarray(img, mode="RGB")
    scale = max(1, min(10, int(960 / max(w, h))))
    pil_up = pil.resize((w * scale, h * scale), resample=Image.NEAREST)

    draw = ImageDraw.Draw(pil_up)
    if player_pos and len(player_pos) >= 3:
        px = (player_pos[0] - x0) * scale + scale // 2
        pz = (player_pos[2] - z0) * scale + scale // 2
        if 0 <= px < pil_up.width and 0 <= pz < pil_up.height:
            r = max(5, scale)
            draw.ellipse([px - r, pz - r, px + r, pz + r], outline=(255, 80, 80), width=2)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    pil_up.save(out_png)
    return {
        "center": [(min_x + max_x) // 2, (min_z + max_z) // 2],
        "span_blocks": max(max_x - min_x + 1, max_z - min_z + 1),
        "non_air_columns": len(columns),
        "bounds": [min_x, min_z, max_x, max_z],
    }
