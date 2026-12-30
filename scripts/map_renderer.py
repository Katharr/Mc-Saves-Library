"""Map renderer orchestrating hotspot-only multi-cluster uNmINeD web tile maps + Beta .mcr fallback."""

from __future__ import annotations
import json
import math
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from hotspot_finder import (
    _parse_region_coords,
    estimate_surface_y,
    find_dimension_hotspots,
    find_nether_roof_hotspots,
    render_legacy_mcr,
)

DIM_UNMINED_NUM = {"overworld": "0", "nether": "-1", "end": "1"}
DIM_UNMINED_NAME = {"overworld": "overworld", "nether": "nether", "end": "end"}
DIM_ZH = {"overworld": "主世界", "nether": "下界", "end": "末地"}

BRIDGE_GUARD = "<!-- MC_SAVES_BRIDGE -->"

PIN_COLORS = {
    "pin_spawn.png": (52, 211, 153),   # emerald
    "pin_base.png": (245, 158, 11),    # amber
    "pin_farm.png": (167, 139, 250),   # purple
    "pin_bed.png": (251, 113, 133),    # rose
    "pin_player.png": (56, 189, 248),  # sky
}

REGION_JS_RE = re.compile(
    r"\{\s*x:\s*(-?\d+)\s*,\s*z:\s*(-?\d+)\s*,\s*m:\s*new\s+Uint32Array\(\[([^\]]*)\]\)\s*\}"
)


def find_unmined_exe(project_root: Path) -> Path:
    hits = list((project_root / "tools" / "unmined").rglob("unmined-cli.exe"))
    if not hits:
        raise FileNotFoundError("unmined-cli.exe not found in tools/unmined")
    return hits[0]


def _make_pin_icon(out_path: Path, rgb: tuple[int, int, int]) -> None:
    S = 32
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([4, 6, 28, 30], fill=(0, 0, 0, 120))
    d.ellipse([4, 4, 28, 28], fill=(255, 255, 255, 255))
    d.ellipse([7, 7, 25, 25], fill=(rgb[0], rgb[1], rgb[2], 255))
    d.ellipse([11, 10, 16, 15], fill=(255, 255, 255, 175))
    img.resize((20, 20), Image.LANCZOS).save(out_path, format="PNG")


def run_unmined_image(
    unmined_exe: Path,
    world_path: Path,
    out_png: Path,
    dimension: str,
    center_x: int,
    center_z: int,
    span_blocks: int = 768,
    zoom: int = 0,
    top_y: int | None = None,
    trim: bool = True,
    shadows: str = "2d",
    background: str = "#0b1120",
) -> bool:
    out_png.parent.mkdir(parents=True, exist_ok=True)
    x0 = center_x - span_blocks // 2
    z0 = center_z - span_blocks // 2
    area = f"b({x0},{z0},{span_blocks},{span_blocks})"
    cmd = [
        str(unmined_exe),
        "image",
        "render",
        f"--world={world_path}",
        f"--output={out_png}",
        f"--dimension={DIM_UNMINED_NUM.get(dimension, '0')}",
        f"--area={area}",
        f"--zoom={zoom}",
        f"--shadows={shadows}",
        f"--background={background}",
        "-c",
        "--log-level=warning",
    ]
    if trim:
        cmd.append("--trim")
    if top_y is not None:
        cmd.append(f"--topY={top_y}")
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0 or not out_png.is_file() or out_png.stat().st_size == 0:
        print(
            f"  [warn] unmined image failed ({out_png.name}): rc={res.returncode} "
            f"{res.stderr.strip()[:200]} {res.stdout.strip()[:200]}"
        )
        return False
    return True


def _parse_regions_js(path: Path) -> dict[tuple[int, int], list[int]]:
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8", errors="replace")
    groups: dict[tuple[int, int], list[int]] = {}
    for m in REGION_JS_RE.finditer(text):
        gx, gz = int(m.group(1)), int(m.group(2))
        nums = [int(x.strip()) & 0xFFFFFFFF for x in m.group(3).split(",") if x.strip()]
        if nums:
            groups[(gx, gz)] = nums
    return groups


def _write_regions_js(path: Path, groups: dict[tuple[int, int], list[int]]) -> None:
    lines = ["var UnminedRegions = ["]
    for (gx, gz) in sorted(groups.keys()):
        arr = ",".join(str(v & 0xFFFFFFFF) for v in groups[(gx, gz)])
        lines.append(f"{{ x: {gx}, z: {gz}, m: new Uint32Array([{arr}]) }},")
    lines.append("];")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _merge_regions_js(dst_path: Path, src_path: Path) -> None:
    dst_groups = _parse_regions_js(dst_path)
    src_groups = _parse_regions_js(src_path)
    for key, src_arr in src_groups.items():
        if key not in dst_groups:
            dst_groups[key] = list(src_arr)
        else:
            cur = dst_groups[key]
            for i in range(min(len(cur), len(src_arr))):
                cur[i] = (cur[i] | src_arr[i]) & 0xFFFFFFFF
    _write_regions_js(dst_path, dst_groups)


def _merge_tiles_dir(dst_tiles: Path, src_tiles: Path) -> None:
    if not src_tiles.is_dir():
        return
    dst_tiles.mkdir(parents=True, exist_ok=True)
    for src_file in src_tiles.rglob("*"):
        if not src_file.is_file():
            continue
        rel = src_file.relative_to(src_tiles)
        dst_file = dst_tiles / rel
        if not dst_file.is_file():
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src_file), str(dst_file))
        elif src_file.suffix.lower() not in (".webp", ".png", ".jpg", ".jpeg"):
            # Skip non-image metadata CSVs cleanly
            continue
        else:
            # Shared zoomed-out overview tile: alpha-composite cluster pixels cleanly
            try:
                with Image.open(dst_file) as d_raw, Image.open(src_file) as s_raw:
                    dst_im = d_raw.convert("RGBA")
                    src_im = s_raw.convert("RGBA")
                    if dst_im.size != src_im.size:
                        src_im = src_im.resize(dst_im.size, Image.NEAREST)
                    merged = Image.alpha_composite(dst_im, src_im)
                    merged.save(dst_file, format="WEBP", quality=75, method=4)
            except Exception as e:
                print(f"  [warn] failed merging tile {rel}: {e}")


def _update_properties_js(props_path: Path, union_bounds: list[int], center_x: int, center_z: int) -> None:
    if not props_path.is_file():
        return
    text = props_path.read_text(encoding="utf-8", errors="replace")
    replacements = {
        "minRegionX": str(int(union_bounds[0])),
        "minRegionZ": str(int(union_bounds[1])),
        "maxRegionX": str(int(union_bounds[2])),
        "maxRegionZ": str(int(union_bounds[3])),
        "centerX": str(int(center_x)),
        "centerZ": str(int(center_z)),
    }
    for k, v in replacements.items():
        text = re.sub(rf"(\b{k}\s*:\s*)-?\d+", rf"\g<1>{v}", text)
    props_path.write_text(text, encoding="utf-8")


def compute_hotspot_clusters(
    region_dir: Path,
    hotspots: list[dict],
    anchors: list[tuple[int, int, str, int]],
    max_total_regions: int = 64,
    max_cluster_regions: int = 40,
) -> dict[str, Any]:
    """Group distant hotspots/spawn/beds into disjoint compact bounding boxes to avoid rendering wilderness."""
    all_regions: set[tuple[int, int]] = set()
    if region_dir.is_dir():
        for f in region_dir.iterdir():
            if f.is_file() and f.suffix == ".mca" and f.stat().st_size > 0:
                rc = _parse_region_coords(f)
                if rc is not None:
                    all_regions.add(rc)

    total_regions = len(all_regions)
    if total_regions == 0:
        return {
            "coverage": "full",
            "clusters": [],
            "union_bounds": None,
            "rendered_regions": 0,
            "total_regions": 0,
            "zoomout": 4,
            "primary_center": None,
        }

    f_min_rx = min(r[0] for r in all_regions)
    f_max_rx = max(r[0] for r in all_regions)
    f_min_rz = min(r[1] for r in all_regions)
    f_max_rz = max(r[1] for r in all_regions)
    max_span_regions = max(f_max_rx - f_min_rx + 1, f_max_rz - f_min_rz + 1)
    full_zoomout = min(7, max(4, math.ceil(math.log2(max(max_span_regions, 4))) + 1))

    def regs_in_box(b: list[int]) -> set[tuple[int, int]]:
        return {r for r in all_regions if b[0] <= r[0] <= b[2] and b[1] <= r[1] <= b[3]}

    def make_box(rx: int, rz: int, pad: int) -> list[int]:
        return [
            max(f_min_rx, rx - pad),
            max(f_min_rz, rz - pad),
            min(f_max_rx, rx + pad),
            min(f_max_rz, rz + pad),
        ]

    # Gather every interest point: all Top-5 hotspots, world spawn, real player beds, real player positions
    points: list[dict[str, Any]] = []
    for idx, h in enumerate(hotspots):
        cx, cz = int(h["center"][0]), int(h["center"][1])
        rx, rz = cx // 512, cz // 512
        if regs_in_box(make_box(rx, rz, 1)):
            points.append({"rx": rx, "rz": rz, "cx": cx, "cz": cz, "weight": 1000 - idx * 80})
    for ax, az, lbl, pri in anchors:
        if pri < 150:
            continue
        rx, rz = int(ax) // 512, int(az) // 512
        if regs_in_box(make_box(rx, rz, 1)):
            w = 900 if "出生点" in lbl else (850 if pri >= 400 else 550)
            points.append({"rx": rx, "rz": rz, "cx": int(ax), "cz": int(az), "weight": w})

    if not points:
        rx0, rz0 = (f_min_rx + f_max_rx) // 2, (f_min_rz + f_max_rz) // 2
        b0 = make_box(rx0, rz0, 1)
        return {
            "coverage": "hotspots",
            "clusters": [{"area_arg": f"r(({b0[0]},{b0[1]}),({b0[2]},{b0[3]}))", "bounds": b0}],
            "union_bounds": b0,
            "rendered_regions": len(regs_in_box(b0)),
            "total_regions": total_regions,
            "zoomout": full_zoomout,
            "primary_center": [rx0 * 512 + 256, rz0 * 512 + 256],
        }

    # Build initial padded mini-clusters (pad=1 => up to 3x3 regions = 1536x1536 blocks)
    clusters: list[dict[str, Any]] = []
    for pt in points:
        b = make_box(pt["rx"], pt["rz"], 1)
        # Keep tight unpadded bounds too in case total budget gets tight
        clusters.append({
            "bounds": b,
            "points": [pt],
            "weight": pt["weight"],
            "regs": regs_in_box(b),
        })

    # Iteratively merge nearby clusters when extra wilderness overhead is small
    while True:
        best_pair: tuple[int, int] | None = None
        best_extra = 10**9
        best_merged_box: list[int] | None = None
        best_merged_regs: set[tuple[int, int]] | None = None

        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                a, b = clusters[i], clusters[j]
                ab, bb = a["bounds"], b["bounds"]
                gap_x = max(0, max(ab[0], bb[0]) - min(ab[2], bb[2]))
                gap_z = max(0, max(ab[1], bb[1]) - min(ab[3], bb[3]))
                mb = [min(ab[0], bb[0]), min(ab[1], bb[1]), max(ab[2], bb[2]), max(ab[3], bb[3])]
                mregs = regs_in_box(mb)
                if len(mregs) > max_cluster_regions:
                    continue
                extra = len(mregs) - len(a["regs"] | b["regs"])
                if (gap_x <= 2 and gap_z <= 2) or extra <= 8:
                    if extra < best_extra:
                        best_extra = extra
                        best_pair = (i, j)
                        best_merged_box = mb
                        best_merged_regs = mregs

        if best_pair is None or best_merged_box is None or best_merged_regs is None:
            break
        i, j = best_pair
        merged = {
            "bounds": best_merged_box,
            "points": clusters[i]["points"] + clusters[j]["points"],
            "weight": clusters[i]["weight"] + clusters[j]["weight"],
            "regs": best_merged_regs,
        }
        clusters[i] = merged
        del clusters[j]

    # Sort richest cluster first (e.g., Main Town with Spawn + Beds + multiple hotspots)
    clusters.sort(key=lambda c: c["weight"], reverse=True)

    # Enforce total region budget while preserving coverage under EVERY interest point
    selected_boxes: list[list[int]] = []
    covered_regs: set[tuple[int, int]] = set()
    for c in clusters:
        new_union = covered_regs | c["regs"]
        if len(new_union) <= max_total_regions:
            selected_boxes.append(c["bounds"])
            covered_regs = new_union
        else:
            # Shrink tightly to exact region coords of interest points (0 padding)
            pt_rxs = [p["rx"] for p in c["points"]]
            pt_rzs = [p["rz"] for p in c["points"]]
            tight_box = [min(pt_rxs), min(pt_rzs), max(pt_rxs), max(pt_rzs)]
            tight_regs = regs_in_box(tight_box)
            if tight_regs:
                selected_boxes.append(tight_box)
                covered_regs |= tight_regs
            else:
                # Fallback: keep each point's own 1x1 box if it contains non-empty region
                for p in c["points"]:
                    one = [p["rx"], p["rz"], p["rx"], p["rz"]]
                    one_regs = regs_in_box(one)
                    if one_regs:
                        selected_boxes.append(one)
                        covered_regs |= one_regs

    # Deduplicate exact identical boxes
    uniq_boxes: list[list[int]] = []
    seen_b: set[tuple[int, int, int, int]] = set()
    for b in selected_boxes:
        t = (b[0], b[1], b[2], b[3])
        if t not in seen_b:
            seen_b.add(t)
            uniq_boxes.append(b)
    selected_boxes = uniq_boxes

    # Compute exact rendered region union across selected boxes
    rendered_set: set[tuple[int, int]] = set()
    for b in selected_boxes:
        rendered_set |= regs_in_box(b)
    rendered_regions = len(rendered_set)

    if rendered_regions >= total_regions:
        return {
            "coverage": "full",
            "clusters": [{"area_arg": None, "bounds": [f_min_rx, f_min_rz, f_max_rx, f_max_rz]}],
            "union_bounds": [f_min_rx, f_min_rz, f_max_rx, f_max_rz],
            "rendered_regions": total_regions,
            "total_regions": total_regions,
            "zoomout": full_zoomout,
            "primary_center": None,
        }

    u_min_rx = min(b[0] for b in selected_boxes)
    u_min_rz = min(b[1] for b in selected_boxes)
    u_max_rx = max(b[2] for b in selected_boxes)
    u_max_rz = max(b[3] for b in selected_boxes)

    # Pick highest-weight point inside top cluster as primary camera center
    top_pt = max(clusters[0]["points"], key=lambda p: p["weight"])
    primary_center = [int(top_pt["cx"]), int(top_pt["cz"])]

    return {
        "coverage": "hotspots",
        "clusters": [
            {"area_arg": f"r(({b[0]},{b[1]}),({b[2]},{b[3]}))", "bounds": b}
            for b in selected_boxes
        ],
        "union_bounds": [u_min_rx, u_min_rz, u_max_rx, u_max_rz],
        "rendered_regions": rendered_regions,
        "total_regions": total_regions,
        "zoomout": full_zoomout,
        "primary_center": primary_center,
    }


def run_unmined_web(
    unmined_exe: Path,
    world_path: Path,
    out_dir: Path,
    dimension: str,
    center_x: int,
    center_z: int,
    area_arg: str | None = None,
    zoomout: int = 5,
    zoomin: int = 2,
    top_y: int | None = None,
    force: bool = False,
) -> str | None:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(unmined_exe),
        "web",
        "render",
        f"--world={world_path}",
        f"--output={out_dir}",
        f"--dimension={DIM_UNMINED_NAME.get(dimension, 'overworld')}",
        f"--zoomout={zoomout}",
        f"--zoomin={zoomin}",
        f"--centerx={center_x}",
        f"--centerz={center_z}",
        "--imageformat=webp",
        "--webp-format=lossy",
        "--webp-quality=75",
        "--enablegrid=true",
        "--showgrid=false",
        "--shadows=2d",
        "-c",
        "--log-level=warning",
    ]
    if area_arg:
        cmd.append(f"--area={area_arg}")
    if top_y is not None:
        cmd.append(f"--topY={top_y}")
    if force:
        cmd.append("-f")

    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        print(
            f"  [warn] unmined web failed ({out_dir.name}): rc={res.returncode} "
            f"{res.stderr.strip()[:250]} {res.stdout.strip()[:250]}"
        )
        return None
    for candidate in ("index.html", "unmined.index.html"):
        if (out_dir / candidate).is_file():
            return candidate
    return None


def render_multi_cluster_web(
    unmined_exe: Path,
    world_path: Path,
    out_dir: Path,
    dimension: str,
    center_x: int,
    center_z: int,
    clusters: list[dict[str, Any]],
    union_bounds: list[int] | None,
    zoomout: int = 5,
    zoomin: int = 2,
    top_y: int | None = None,
) -> str | None:
    """Render one or multiple disjoint hotspot clusters and seamlessly merge tiles + region bitmasks."""
    if not clusters:
        return None
    tiles_dir = out_dir / "tiles"
    if tiles_dir.is_dir():
        shutil.rmtree(tiles_dir, ignore_errors=True)

    # Render cluster 0 into out_dir
    entry = run_unmined_web(
        unmined_exe=unmined_exe,
        world_path=world_path,
        out_dir=out_dir,
        dimension=dimension,
        center_x=center_x,
        center_z=center_z,
        area_arg=clusters[0]["area_arg"],
        zoomout=zoomout,
        zoomin=zoomin,
        top_y=top_y,
    )
    if not entry:
        return None

    # Render remaining disjoint clusters into temp dirs and alpha-merge into out_dir
    for idx, cl in enumerate(clusters[1:], start=1):
        tmp_dir = out_dir / f"_tmp_cluster_{idx}"
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        ok_sub = run_unmined_web(
            unmined_exe=unmined_exe,
            world_path=world_path,
            out_dir=tmp_dir,
            dimension=dimension,
            center_x=center_x,
            center_z=center_z,
            area_arg=cl["area_arg"],
            zoomout=zoomout,
            zoomin=zoomin,
            top_y=top_y,
        )
        if ok_sub:
            _merge_tiles_dir(out_dir / "tiles", tmp_dir / "tiles")
            _merge_regions_js(out_dir / "unmined.map.regions.js", tmp_dir / "unmined.map.regions.js")
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if len(clusters) >= 2 and union_bounds is not None:
        _update_properties_js(out_dir / "unmined.map.properties.js", union_bounds, center_x, center_z)

    return entry


def inject_map_enhancements(out_dir: Path, markers: list[dict]) -> None:
    """Create tiny crisp pin icons, write custom.markers.js, and patch index.html with over-zoom + flyTo bridge."""
    for fname, rgb in PIN_COLORS.items():
        pin_file = out_dir / fname
        if not pin_file.is_file():
            _make_pin_icon(pin_file, rgb)

    kind_to_pin = {
        "spawn": "pin_spawn.png",
        "base": "pin_base.png",
        "farm": "pin_farm.png",
        "bed": "pin_bed.png",
        "player": "pin_player.png",
    }

    js_markers = []
    for m in markers:
        pin = kind_to_pin.get(m.get("kind", "base"), "pin_base.png")
        js_markers.append({
            "x": int(m["x"]),
            "z": int(m["z"]),
            "image": pin,
            "imageAnchor": [0.5, 0.5],
            "imageScale": 0.9,
            "text": str(m["label"]),
            "textColor": "#f8fafc",
            "textBackgroundColor": "#0b1120dd",
            "textPadding": [2, 5, 2, 5],
            "offsetX": 0,
            "offsetY": 18,
            "font": "bold 12px 'Microsoft YaHei', 'Segoe UI', Arial, sans-serif",
        })

    markers_js = (
        "/* Auto-generated by Mc-Saves-Library */\n"
        "UnminedCustomMarkers = "
        + json.dumps({"isEnabled": True, "markers": js_markers}, ensure_ascii=False, indent=2)
        + ";\n"
    )
    (out_dir / "custom.markers.js").write_text(markers_js, encoding="utf-8")

    index_path = out_dir / "index.html"
    if not index_path.is_file():
        return
    html = index_path.read_text(encoding="utf-8", errors="replace")
    if BRIDGE_GUARD in html:
        return

    bridge_snippet = f"""
{BRIDGE_GUARD}
<style>
  html, body, #map {{ background: #0b1120 !important; }}
  #map canvas {{ image-rendering: pixelated; image-rendering: crisp-edges; }}
  .ol-mouse-position {{
    background: rgba(11,17,32,0.82) !important;
    color: #e2e8f0 !important;
    border: 1px solid rgba(148,163,184,0.28) !important;
    border-radius: 6px !important;
    padding: 3px 8px !important;
    font-family: ui-monospace, Consolas, monospace !important;
  }}
</style>
<script>
  (function() {{
    if (typeof unmined === 'undefined' || !unmined.olMap || typeof UnminedMapProperties === 'undefined') return;
    try {{
      var oldView = unmined.olMap.getView();
      var baseRes = oldView.getResolutions();
      if (!baseRes || !baseRes.length) return;
      var nativeMaxZoom = baseRes.length - 1;
      var last = baseRes[nativeMaxZoom];
      var extraRes = baseRes.concat([last / 2, last / 4, last / 8]);
      var minX = UnminedMapProperties.minRegionX * 512;
      var minZ = UnminedMapProperties.minRegionZ * 512;
      var maxX = (UnminedMapProperties.maxRegionX + 1) * 512;
      var maxZ = (UnminedMapProperties.maxRegionZ + 1) * 512;
      var mapExtent = ol.proj.transformExtent(
        ol.extent.boundingExtent([[minX, minZ], [maxX, maxZ]]),
        unmined.dataProjection,
        unmined.viewProjection
      );
      unmined.olMap.getLayers().forEach(function(layer) {{
        if (layer && typeof layer.getSource === 'function') {{
          var src = layer.getSource();
          if (src && typeof src.set === 'function') {{
            src.interpolate_ = false;
          }}
        }}
      }});
      var newView = new ol.View({{
        center: oldView.getCenter(),
        extent: mapExtent,
        projection: unmined.viewProjection,
        resolutions: extraRes,
        maxZoom: extraRes.length - 1,
        zoom: Math.min(nativeMaxZoom, Math.max(0, (oldView.getZoom() || 0))),
        constrainResolution: false,
        showFullExtent: true,
        constrainOnlyCenter: true,
        enableRotation: false
      }});
      unmined.olMap.setView(newView);
      window.__MC_NATIVE_MAX_ZOOM__ = nativeMaxZoom;
    }} catch (err) {{}}
  }})();

  window.addEventListener('message', function(ev) {{
    var d = ev && ev.data;
    if (!d || d.type !== 'flyTo' || typeof unmined === 'undefined' || !unmined.olMap) return;
    try {{
      var x = Number(d.x), z = Number(d.z);
      if (!isFinite(x) || !isFinite(z)) return;
      var view = unmined.olMap.getView();
      var target = ol.proj.transform([x, z], unmined.dataProjection, unmined.viewProjection);
      var maxZ = view.getMaxZoom();
      var minZ = view.getMinZoom() ?? 0;
      var nativeMax = (typeof window.__MC_NATIVE_MAX_ZOOM__ === 'number') ? window.__MC_NATIVE_MAX_ZOOM__ : maxZ;
      var desired = (typeof d.zoom === 'number' && isFinite(d.zoom)) ? d.zoom : nativeMax;
      var nextZ = Math.max(minZ, Math.min(maxZ, desired));
      view.animate({{ center: target, zoom: nextZ, duration: 450 }});
      if (typeof unmined.placeRedDotMarker === 'function') {{
        unmined.placeRedDotMarker([x, z]);
      }}
    }} catch (err) {{}}
  }});
</script>
"""
    if "</body>" in html:
        html = html.replace("</body>", bridge_snippet + "</body>", 1)
    else:
        html = html + bridge_snippet
    index_path.write_text(html, encoding="utf-8")


def _anchors_for_dim(save_info: dict, dim: str) -> list[tuple[int, int, str, int]]:
    anchors: list[tuple[int, int, str, int]] = []
    for p in save_info.get("players", []):
        name = p.get("name", p.get("uuid", "")[:8])
        is_real = not p.get("is_bot", False)
        rp = p.get("respawn")
        if rp and rp.get("dimension") == dim and rp.get("pos"):
            bonus = 420 if is_real else 80
            anchors.append((int(rp["pos"][0]), int(rp["pos"][2]), f"{name} 床/重生点", bonus))
        if p.get("dimension") == dim and p.get("pos"):
            bonus = 180 if is_real else 40
            anchors.append((int(p["pos"][0]), int(p["pos"][2]), f"{name} 下线点", bonus))
    sp = save_info.get("spawn")
    if sp and sp.get("dimension") == dim and sp.get("pos"):
        anchors.append((int(sp["pos"][0]), int(sp["pos"][2]), "世界出生点", 320))
    return anchors


def _build_dim_markers(save_info: dict, dim: str, hotspots: list[dict]) -> list[dict]:
    markers: list[dict] = []
    sp = save_info.get("spawn")
    if sp and sp.get("dimension") == dim and sp.get("pos"):
        markers.append({
            "kind": "spawn",
            "group": "世界出生点",
            "label": "出生点",
            "x": int(sp["pos"][0]),
            "z": int(sp["pos"][2]),
            "y": int(sp["pos"][1]) if len(sp["pos"]) > 1 else None,
            "detail": f"世界出生点 ({int(sp['pos'][0])}, {int(sp['pos'][2])})",
        })

    for idx, h in enumerate(hotspots, start=1):
        markers.append({
            "kind": "base",
            "group": "活跃热点",
            "label": f"热点 {idx}",
            "x": int(h["center"][0]),
            "z": int(h["center"][1]),
            "y": int(h.get("surface_y", 64)),
            "detail": h.get("reason", ""),
        })

    for p in save_info.get("players", []):
        if p.get("is_bot", False):
            continue
        pname = p.get("name", p.get("uuid", "")[:8])
        rp = p.get("respawn")
        if rp and rp.get("dimension") == dim and rp.get("pos"):
            markers.append({
                "kind": "bed",
                "group": "玩家床位",
                "label": f"{pname} 床",
                "x": int(rp["pos"][0]),
                "z": int(rp["pos"][2]),
                "y": int(rp["pos"][1]),
                "detail": f"重生点 Y={int(rp['pos'][1])}",
            })
        if p.get("dimension") == dim and p.get("pos"):
            hrs = p.get("stats", {}).get("play_time_hours", 0)
            markers.append({
                "kind": "player",
                "group": "玩家位置",
                "label": pname,
                "x": int(p["pos"][0]),
                "z": int(p["pos"][2]),
                "y": int(p["pos"][1]),
                "detail": f"最后位置 Y={int(p['pos'][1])}" + (f" · {hrs}h" if hrs else ""),
            })
    return markers


def render_save_maps(
    save_info: dict,
    unmined_exe: Path,
    assets_dir: Path,
    maps_dir: Path,
    enable_web_map: bool = True,
) -> tuple[list[dict], list[dict], dict[str, list[dict]]]:
    save_id = save_info["id"]
    world_path = Path(save_info["path"])
    out_assets = assets_dir / save_id
    out_assets.mkdir(parents=True, exist_ok=True)
    views: list[dict[str, Any]] = []
    maps: list[dict[str, Any]] = []
    hotspots_by_dim: dict[str, list[dict]] = {}

    if save_info["layout"] == "legacy_mcregion":
        player_pos = save_info["players"][0]["pos"] if save_info.get("players") else None
        out_png = out_assets / "cover.png"
        rdir = Path(save_info["region_dirs"]["overworld"])
        meta = render_legacy_mcr(rdir, out_png, player_pos=player_pos)
        if meta:
            views.append({
                "kind": "2d",
                "title": "主世界 · 空岛全景",
                "dimension": "overworld",
                "dim_label": "主世界 (2011 .mcr)",
                "file": f"assets/{save_id}/{out_png.name}",
                "center": meta["center"],
                "span_blocks": meta["span_blocks"],
                "surface_y": 64,
                "reason": f"扫描全部 .mcr 非空气方块 ({meta['non_air_columns']} 列)，精准框选空岛范围",
            })
            hotspots_by_dim["overworld"] = [{"center": meta["center"], "surface_y": 64, "tag": "空岛全景"}]
        return views, [], hotspots_by_dim

    rdirs = save_info.get("region_dirs", {})
    is_small = save_info["size_mb"] < 30

    # 1. Overworld
    if "overworld" in rdirs:
        ov_rdir = Path(rdirs["overworld"])
        anchors = _anchors_for_dim(save_info, "overworld")
        scan = find_dimension_hotspots(ov_rdir, anchors, max_hotspots=1 if is_small else 5, cluster_radius=400)
        hotspots = scan["hotspots"]
        for h in hotspots:
            h["surface_y"] = estimate_surface_y(ov_rdir, h["center"][0], h["center"][1], "overworld")
        hotspots_by_dim["overworld"] = hotspots

        if hotspots:
            plan = compute_hotspot_clusters(
                ov_rdir, hotspots, anchors, max_total_regions=64, max_cluster_regions=40
            )
            primary_center = plan["primary_center"] or hotspots[0]["center"]
            cx, cz = int(primary_center[0]), int(primary_center[1])
            cover_span = 512 if is_small else 768
            if run_unmined_image(
                unmined_exe, world_path, out_assets / "cover.png",
                dimension="overworld", center_x=cx, center_z=cz,
                span_blocks=cover_span, zoom=0, trim=True,
            ):
                views.append({
                    "kind": "2d",
                    "title": "主世界 · 热点预览",
                    "dimension": "overworld",
                    "dim_label": "主世界",
                    "file": f"assets/{save_id}/cover.png",
                    "center": [cx, cz],
                    "span_blocks": cover_span,
                    "surface_y": hotspots[0].get("surface_y", 64),
                    "reason": hotspots[0]["reason"],
                })

            if enable_web_map:
                markers = _build_dim_markers(save_info, "overworld", hotspots)
                map_key = "overworld"
                web_out = maps_dir / save_id / map_key
                t0 = time.time()
                print(
                    f"  -> Web map [{map_key}] {plan['coverage']} "
                    f"({plan['rendered_regions']}/{plan['total_regions']} regions, "
                    f"{len(plan['clusters'])} clusters, zoomout={plan['zoomout']}) ..."
                )
                entry = render_multi_cluster_web(
                    unmined_exe, world_path, web_out,
                    dimension="overworld", center_x=cx, center_z=cz,
                    clusters=plan["clusters"], union_bounds=plan["union_bounds"],
                    zoomout=plan["zoomout"], zoomin=2,
                )
                if entry:
                    inject_map_enhancements(web_out, markers)
                    print(f"     done in {time.time() - t0:.1f}s")
                    maps.append({
                        "key": map_key,
                        "dimension": "overworld",
                        "label": "主世界",
                        "url": f"maps/{save_id}/{map_key}/{entry}",
                        "coverage": plan["coverage"],
                        "clusters": len(plan["clusters"]),
                        "rendered_regions": plan["rendered_regions"],
                        "total_regions": plan["total_regions"],
                        "zoomout": plan["zoomout"],
                        "top_y": None,
                        "center": [cx, cz],
                        "markers": markers,
                        "render_ts": int(time.time()),
                    })

    # 2. Nether (roof only, auto-detected by real Y>=128 manmade blocks / block entities)
    if "nether" in rdirs and save_info["dimensions"].get("nether", {}).get("region_files_non_empty", 0) > 0:
        n_rdir = Path(rdirs["nether"])
        n_roof_anchors = [
            (int(p["pos"][0]), int(p["pos"][2]), p.get("name", "玩家"), 80)
            for p in save_info.get("players", [])
            if p.get("dimension") == "nether" and p.get("pos") and p["pos"][1] >= 127
        ]
        n_scan = find_nether_roof_hotspots(n_rdir, n_roof_anchors, max_hotspots=3, cluster_radius=300)
        n_hotspots = n_scan["hotspots"]
        hotspots_by_dim["nether"] = n_hotspots

        if enable_web_map and n_scan["has_roof_builds"]:
            n_markers = _build_dim_markers(save_info, "nether", n_hotspots)
            n_plan = compute_hotspot_clusters(
                n_rdir, n_hotspots, n_roof_anchors, max_total_regions=32, max_cluster_regions=24
            )
            nc = n_plan["primary_center"] or (n_hotspots[0]["center"] if n_hotspots else [0, 0])
            ncx, ncz = int(nc[0]), int(nc[1])

            t0 = time.time()
            nr_key = "nether_roof"
            nr_out = maps_dir / save_id / nr_key
            print(
                f"  -> Web map [{nr_key}] {n_plan['coverage']} "
                f"({n_plan['rendered_regions']}/{n_plan['total_regions']} regions, "
                f"{len(n_plan['clusters'])} clusters, roof_chunks={n_scan['roof_chunks']}) ..."
            )
            entry_r = render_multi_cluster_web(
                unmined_exe, world_path, nr_out,
                dimension="nether", center_x=ncx, center_z=ncz,
                clusters=n_plan["clusters"], union_bounds=n_plan["union_bounds"],
                zoomout=n_plan["zoomout"], zoomin=2, top_y=None,
            )
            if entry_r:
                inject_map_enhancements(nr_out, n_markers)
                print(f"     done in {time.time() - t0:.1f}s")
                maps.append({
                    "key": nr_key,
                    "dimension": "nether",
                    "label": "下界 (屋顶)",
                    "url": f"maps/{save_id}/{nr_key}/{entry_r}",
                    "coverage": n_plan["coverage"],
                    "clusters": len(n_plan["clusters"]),
                    "rendered_regions": n_plan["rendered_regions"],
                    "total_regions": n_plan["total_regions"],
                    "zoomout": n_plan["zoomout"],
                    "top_y": None,
                    "center": [ncx, ncz],
                    "markers": n_markers,
                    "render_ts": int(time.time()),
                })
        else:
            print(f"  [skip] Nether roof: no Y>=128 builds detected")

    # 3. End
    if "end" in rdirs and save_info["dimensions"].get("end", {}).get("size_mb", 0) >= 0.5:
        e_rdir = Path(rdirs["end"])
        e_anchors = _anchors_for_dim(save_info, "end") + [(0, 0, "末地主岛", 100)]
        e_scan = find_dimension_hotspots(e_rdir, e_anchors, max_hotspots=3)
        e_hotspots = e_scan["hotspots"]
        for h in e_hotspots:
            h["surface_y"] = 64
        hotspots_by_dim["end"] = e_hotspots

        if enable_web_map:
            e_markers = _build_dim_markers(save_info, "end", e_hotspots)
            e_plan = compute_hotspot_clusters(
                e_rdir, e_hotspots, e_anchors, max_total_regions=32, max_cluster_regions=24
            )
            ec = e_plan["primary_center"] or (e_hotspots[0]["center"] if e_hotspots else [0, 0])
            ecx, ecz = int(ec[0]), int(ec[1])
            t0 = time.time()
            e_key = "end"
            e_out = maps_dir / save_id / e_key
            print(
                f"  -> Web map [{e_key}] {e_plan['coverage']} "
                f"({e_plan['rendered_regions']}/{e_plan['total_regions']} regions, "
                f"{len(e_plan['clusters'])} clusters) ..."
            )
            entry_e = render_multi_cluster_web(
                unmined_exe, world_path, e_out,
                dimension="end", center_x=ecx, center_z=ecz,
                clusters=e_plan["clusters"], union_bounds=e_plan["union_bounds"],
                zoomout=e_plan["zoomout"], zoomin=2,
            )
            if entry_e:
                inject_map_enhancements(e_out, e_markers)
                print(f"     done in {time.time() - t0:.1f}s")
                maps.append({
                    "key": e_key,
                    "dimension": "end",
                    "label": "末地",
                    "url": f"maps/{save_id}/{e_key}/{entry_e}",
                    "coverage": e_plan["coverage"],
                    "clusters": len(e_plan["clusters"]),
                    "rendered_regions": e_plan["rendered_regions"],
                    "total_regions": e_plan["total_regions"],
                    "zoomout": e_plan["zoomout"],
                    "top_y": None,
                    "center": [ecx, ecz],
                    "markers": e_markers,
                    "render_ts": int(time.time()),
                })

    return views, maps, hotspots_by_dim
