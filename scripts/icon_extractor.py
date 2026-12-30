"""Extract crisp 2D item icons and isometric 3D block icons from vanilla minecraft.jar."""

from __future__ import annotations
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

ICON_SIZE = 32
GRASS_TINT = (145, 189, 89)
FOLIAGE_TINT = (119, 171, 47)
SPRUCE_TINT = (97, 153, 97)
BIRCH_TINT = (128, 167, 85)
WATER_TINT = (63, 118, 228)
LEATHER_TINT = (160, 101, 64)
POTION_TINT = (56, 93, 198)

COLOR_RGB: dict[str, tuple[int, int, int]] = {
    "white": (249, 255, 254),
    "orange": (249, 128, 29),
    "magenta": (199, 78, 189),
    "light_blue": (58, 179, 218),
    "yellow": (254, 216, 61),
    "lime": (128, 199, 31),
    "pink": (243, 139, 170),
    "gray": (71, 79, 82),
    "light_gray": (157, 157, 151),
    "cyan": (22, 156, 156),
    "purple": (137, 50, 184),
    "blue": (60, 68, 170),
    "brown": (131, 84, 50),
    "green": (94, 124, 22),
    "red": (176, 46, 38),
    "black": (29, 29, 33),
}

FLAT_PARENTS = (
    "item/generated",
    "item/handheld",
    "item/handheld_rod",
    "item/handheld_mace",
    "block/cross",
    "block/tinted_cross",
    "block/rail",
    "block/template_rail",
    "block/template_glass_pane",
    "block/pane",
    "block/torch",
    "block/template_torch",
    "block/flower",
    "block/crop",
    "block/ladder",
    "block/vine",
    "block/iron_bars",
    "block/door",
    "block/template_hanging_lantern",
    "block/lantern",
    "block/chain",
    "block/cobweb",
    "block/seagrass",
    "block/amethyst_cluster",
)

SLAB_HINTS = ("_slab", "slab")
CARPET_HINTS = ("_carpet", "moss_carpet", "pale_moss_carpet", "snow")
PLATE_HINTS = ("_pressure_plate",)


def collect_item_ids(saves: list[dict]) -> set[str]:
    """Recursively collect all item IDs across players, equipment, inventory, ender chest, and containers."""
    ids: set[str] = set()

    def walk_item(it: dict | None) -> None:
        if not isinstance(it, dict):
            return
        iid = it.get("id")
        if isinstance(iid, str) and iid:
            ids.add(iid)
        for sub in it.get("container_items", []) or []:
            walk_item(sub)

    for s in saves:
        for p in s.get("players", []) or []:
            for eq in (p.get("equipment") or {}).values():
                walk_item(eq)
            for it in p.get("inventory", []) or []:
                walk_item(it)
            for it in p.get("ender_chest", []) or []:
                walk_item(it)
    return ids


def _strip_ns(path: str) -> str:
    return path.split(":", 1)[1] if ":" in path else path


def _load_png(zf: zipfile.ZipFile, names: set[str], zip_path: str) -> Image.Image | None:
    if zip_path not in names:
        return None
    img = Image.open(io.BytesIO(zf.read(zip_path))).convert("RGBA")
    # Crop animated texture strips (vertical stack of square frames)
    if img.height > img.width and img.height % img.width == 0 and "entity/" not in zip_path:
        img = img.crop((0, 0, img.width, img.width))
    return img


def _load_tex(zf: zipfile.ZipFile, names: set[str], tex_ref: str) -> Image.Image | None:
    if not tex_ref or tex_ref.startswith("#"):
        return None
    rel = _strip_ns(tex_ref)
    if not rel.endswith(".png"):
        rel = rel + ".png"
    for prefix in ("assets/minecraft/textures/", ""):
        img = _load_png(zf, names, prefix + rel)
        if img is not None:
            return img
    return None


def _tint_img(img: Image.Image, rgb: tuple[int, int, int]) -> Image.Image:
    arr = np.array(img, dtype=np.float32)
    arr[..., 0] = arr[..., 0] * (rgb[0] / 255.0)
    arr[..., 1] = arr[..., 1] * (rgb[1] / 255.0)
    arr[..., 2] = arr[..., 2] * (rgb[2] / 255.0)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGBA")


def _shade_img(img: Image.Image, factor: float) -> Image.Image:
    arr = np.array(img, dtype=np.float32)
    arr[..., 0] *= factor
    arr[..., 1] *= factor
    arr[..., 2] *= factor
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGBA")


def _find_affine_coeffs(pa: list[tuple[float, float]], pb: list[tuple[float, float]]) -> tuple[float, ...]:
    """Compute inverse affine transform mapping destination triangles pb -> source pa."""
    matrix = []
    for p1, p2 in zip(pa, pb):
        matrix.append([p2[0], p2[1], 1, 0, 0, 0])
        matrix.append([0, 0, 0, p2[0], p2[1], 1])
    A = np.array(matrix, dtype=np.float64)
    B = np.array([c for pt in pa for c in pt], dtype=np.float64)
    res, _, _, _ = np.linalg.lstsq(A, B, rcond=None)
    return tuple(float(x) for x in res)


def _render_iso_cube(
    top: Image.Image,
    left: Image.Image,
    right: Image.Image,
    height_frac: float = 1.0,
    size: int = ICON_SIZE,
    seam_band: bool = False,
) -> Image.Image:
    """Render a crisp Minecraft-style isometric 3D mini-cube on a supersampled canvas."""
    S = 64
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # Ensure square 16x16 base textures
    def prep(im: Image.Image) -> Image.Image:
        im = im.convert("RGBA")
        if im.width != im.height:
            side = min(im.width, im.height)
            im = im.crop((0, 0, side, side))
        return im.resize((16, 16), Image.NEAREST)

    t_im = prep(top)
    l_im = prep(left)
    r_im = prep(right)

    # Isometric cube geometry in 64x64 space
    cx = 32.0
    dx = 24.0   # half horizontal width of diamond
    dy = 12.0   # quarter vertical height of top diamond
    full_h = 28.0
    h = max(4.0, full_h * height_frac)
    top_y = (S - (2 * dy + full_h)) / 2.0 + (full_h - h)

    # Diamond vertices
    v_top = (cx, top_y)
    v_right = (cx + dx, top_y + dy)
    v_mid = (cx, top_y + 2 * dy)
    v_left = (cx - dx, top_y + dy)
    v_bl = (cx - dx, top_y + dy + h)
    v_bm = (cx, top_y + 2 * dy + h)
    v_br = (cx + dx, top_y + dy + h)

    # Crop vertical strip for slabs/carpets/pressure plates
    if height_frac < 0.99:
        crop_h = max(2, int(round(16 * height_frac)))
        l_src = l_im.crop((0, 16 - crop_h, 16, 16)).resize((16, 16), Image.NEAREST)
        r_src = r_im.crop((0, 16 - crop_h, 16, 16)).resize((16, 16), Image.NEAREST)
    else:
        l_src = l_im
        r_src = r_im

    if seam_band:
        # Subtle shulker box lid seam line composited over opaque face pixels
        for idx_f, face in enumerate((l_src, r_src)):
            ov = Image.new("RGBA", face.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(ov)
            d.line([(0, 10), (15, 10)], fill=(0, 0, 0, 95), width=1)
            d.line([(0, 11), (15, 11)], fill=(0, 0, 0, 45), width=1)
            comp = Image.alpha_composite(face, ov)
            if idx_f == 0:
                l_src = comp
            else:
                r_src = comp

    l_shaded = _shade_img(l_src, 0.80)
    r_shaded = _shade_img(r_src, 0.62)

    def paste_face(src: Image.Image, dst_quad: list[tuple[float, float]]) -> None:
        # dst_quad must be strictly clockwise cyclic: [TL, TR, BR, BL]
        src_pts = [(0.0, 0.0), (16.0, 0.0), (0.0, 16.0)]
        dst_affine_pts = [dst_quad[0], dst_quad[1], dst_quad[3]]
        coeffs = _find_affine_coeffs(src_pts, dst_affine_pts)
        warped = src.transform((S, S), Image.AFFINE, coeffs, resample=Image.NEAREST)
        # Mask tightly to the convex parallelogram polygon
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).polygon(dst_quad, fill=255)
        layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        layer.paste(warped, (0, 0), mask)
        canvas.alpha_composite(layer)

    paste_face(t_im, [v_top, v_right, v_mid, v_left])
    paste_face(l_shaded, [v_left, v_mid, v_bm, v_bl])
    paste_face(r_shaded, [v_mid, v_right, v_br, v_bm])

    return canvas.resize((size, size), Image.LANCZOS)


def _render_chest_icon(zf: zipfile.ZipFile, names: set[str], tex_name: str, size: int = ICON_SIZE) -> Image.Image | None:
    path = f"assets/minecraft/textures/entity/chest/{tex_name}.png"
    sheet = _load_png(zf, names, path)
    if sheet is None:
        return None
    # 64x64 entity chest UV layout (vanilla MC): (28,0,42,14) is the closed lid top
    top = sheet.crop((28, 0, 42, 14)).resize((16, 16), Image.NEAREST)
    # Front combines lid front (14,14,28,19) + body front (14,33,28,43)
    front = Image.new("RGBA", (14, 15), (0, 0, 0, 0))
    front.paste(sheet.crop((14, 14, 28, 19)), (0, 0))
    front.paste(sheet.crop((14, 33, 28, 43)), (0, 5))
    # Latch knob
    latch = sheet.crop((1, 1, 3, 5))
    front.paste(latch, (6, 3), latch)
    front = front.resize((16, 16), Image.NEAREST)
    # Side combines lid side (0,14,14,19) + body side (0,33,14,43)
    side = Image.new("RGBA", (14, 15), (0, 0, 0, 0))
    side.paste(sheet.crop((0, 14, 14, 19)), (0, 0))
    side.paste(sheet.crop((0, 33, 14, 43)), (0, 5))
    side = side.resize((16, 16), Image.NEAREST)
    return _render_iso_cube(top, side, front, height_frac=0.92, size=size)


def _render_bed_icon(color: str, size: int = ICON_SIZE) -> Image.Image:
    rgb = COLOR_RGB.get(color, (176, 46, 38))
    canvas = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)
    wood = (146, 112, 64, 255)
    wood_d = (102, 76, 42, 255)
    sheet = (rgb[0], rgb[1], rgb[2], 255)
    sheet_d = (max(0, rgb[0] - 35), max(0, rgb[1] - 35), max(0, rgb[2] - 35), 255)
    # Simple crisp isometric-ish bed pixel sprite
    d.rectangle([2, 8, 13, 11], fill=wood)
    d.rectangle([2, 11, 4, 13], fill=wood_d)
    d.rectangle([11, 11, 13, 13], fill=wood_d)
    d.rectangle([2, 5, 13, 9], fill=sheet)
    d.rectangle([2, 8, 13, 9], fill=sheet_d)
    # Pillow
    d.rectangle([2, 4, 6, 7], fill=(242, 242, 242, 255))
    d.rectangle([2, 6, 6, 7], fill=(205, 205, 210, 255))
    return canvas.resize((size, size), Image.NEAREST)


def _render_banner_icon(color: str, size: int = ICON_SIZE) -> Image.Image:
    rgb = COLOR_RGB.get(color, (240, 240, 240))
    canvas = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)
    d.rectangle([7, 1, 8, 15], fill=(138, 102, 54, 255))
    d.rectangle([4, 1, 11, 2], fill=(158, 120, 66, 255))
    d.rectangle([4, 2, 11, 12], fill=(rgb[0], rgb[1], rgb[2], 255))
    d.rectangle([10, 2, 11, 12], fill=(max(0, rgb[0] - 32), max(0, rgb[1] - 32), max(0, rgb[2] - 32), 255))
    return canvas.resize((size, size), Image.NEAREST)


def _render_head_icon(zf: zipfile.ZipFile, names: set[str], short_id: str, size: int = ICON_SIZE) -> Image.Image | None:
    mapping = {
        "player_head": ("assets/minecraft/textures/entity/player/wide/steve.png", (8, 8, 16, 16), (8, 0, 16, 8), (0, 8, 8, 16)),
        "zombie_head": ("assets/minecraft/textures/entity/zombie/zombie.png", (8, 8, 16, 16), (8, 0, 16, 8), (0, 8, 8, 16)),
        "skeleton_skull": ("assets/minecraft/textures/entity/skeleton/skeleton.png", (8, 8, 16, 16), (8, 0, 16, 8), (0, 8, 8, 16)),
        "wither_skeleton_skull": ("assets/minecraft/textures/entity/skeleton/wither_skeleton.png", (8, 8, 16, 16), (8, 0, 16, 8), (0, 8, 8, 16)),
        "creeper_head": ("assets/minecraft/textures/entity/creeper/creeper.png", (8, 8, 16, 16), (8, 0, 16, 8), (0, 8, 8, 16)),
        "piglin_head": ("assets/minecraft/textures/entity/piglin/piglin.png", (8, 8, 16, 16), (8, 0, 16, 8), (0, 8, 8, 16)),
        "dragon_head": ("assets/minecraft/textures/entity/enderdragon/dragon.png", (112, 30, 128, 46), (128, 30, 144, 46), (128, 30, 144, 46)),
    }
    entry = mapping.get(short_id)
    if not entry:
        return None
    tex_path, front_box, top_box, side_box = entry
    sheet = _load_png(zf, names, tex_path)
    if sheet is None:
        return None
    front = sheet.crop(front_box)
    top = sheet.crop(top_box)
    side = sheet.crop(side_box)
    return _render_iso_cube(top, side, front, height_frac=0.72, size=size)


def _render_shield_icon(size: int = ICON_SIZE) -> Image.Image:
    canvas = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)
    d.rectangle([3, 1, 12, 14], fill=(104, 108, 118, 255))
    d.rectangle([4, 2, 11, 13], fill=(154, 110, 62, 255))
    d.rectangle([7, 2, 8, 13], fill=(176, 132, 78, 255))
    d.rectangle([6, 6, 9, 9], fill=(120, 124, 134, 255))
    d.point([(3, 14), (12, 14)], fill=(0, 0, 0, 0))
    return canvas.resize((size, size), Image.NEAREST)


def _unwrap_item_model(node: Any) -> str | None:
    if not isinstance(node, dict):
        return None
    t = _strip_ns(str(node.get("type", "")))
    if t == "model" and isinstance(node.get("model"), str):
        return node["model"]
    if t == "special" and isinstance(node.get("base"), str):
        return node["base"]
    if t == "select":
        if "fallback" in node:
            return _unwrap_item_model(node["fallback"])
        cases = node.get("cases", [])
        if cases and isinstance(cases, list):
            return _unwrap_item_model(cases[0].get("model"))
    if t == "range_dispatch":
        if "fallback" in node:
            return _unwrap_item_model(node["fallback"])
        entries = node.get("entries", [])
        if entries and isinstance(entries, list):
            return _unwrap_item_model(entries[0].get("model"))
    if t == "condition":
        return _unwrap_item_model(node.get("on_false") or node.get("on_true"))
    if t == "composite":
        for sub in node.get("models", []):
            res = _unwrap_item_model(sub)
            if res:
                return res
    return None


def _load_model_chain(zf: zipfile.ZipFile, names: set[str], model_ref: str) -> tuple[list[str], dict[str, str]]:
    """Walk parent chain, returning (parents_from_child_to_root, merged_textures)."""
    parents: list[str] = []
    textures: dict[str, str] = {}
    cur = _strip_ns(model_ref)
    seen: set[str] = set()
    for _ in range(12):
        if cur in seen:
            break
        seen.add(cur)
        path = f"assets/minecraft/models/{cur}.json"
        if path not in names:
            break
        try:
            data = json.loads(zf.read(path).decode("utf-8"))
        except Exception:
            break
        for k, v in (data.get("textures") or {}).items():
            if isinstance(v, str):
                textures.setdefault(k, v)
        parent = data.get("parent")
        if not isinstance(parent, str):
            break
        parent_clean = _strip_ns(parent)
        parents.append(parent_clean)
        cur = parent_clean
    return parents, textures


def _resolve_tex_var(textures: dict[str, str], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        val = textures.get(key)
        for _ in range(8):
            if not val:
                break
            if not val.startswith("#"):
                return val
            val = textures.get(val[1:])
    return None


def _needs_tint(short_id: str, tex_ref: str) -> tuple[int, int, int] | None:
    ref = tex_ref.lower()
    if "spruce_leaves" in short_id or "spruce_leaves" in ref:
        return SPRUCE_TINT
    if "birch_leaves" in short_id or "birch_leaves" in ref:
        return BIRCH_TINT
    if "cherry_leaves" in short_id or "pale_oak_leaves" in short_id or "azalea_leaves" in short_id:
        return None
    if any(k in ref for k in ("grass_block_top", "grass_block_side_overlay", "short_grass", "tall_grass", "fern", "lily_pad", "sugar_cane")):
        return GRASS_TINT
    if any(k in ref for k in ("_leaves", "vine")):
        if not any(x in ref for x in ("cherry", "pale_oak", "azalea")):
            return FOLIAGE_TINT
    if "water_" in ref:
        return WATER_TINT
    return None


def _composite_layers(zf: zipfile.ZipFile, names: set[str], layer_refs: list[str], short_id: str) -> Image.Image | None:
    base: Image.Image | None = None
    for ref in layer_refs:
        im = _load_tex(zf, names, ref)
        if im is None:
            continue
        tint = _needs_tint(short_id, ref)
        if tint:
            im = _tint_img(im, tint)
        if base is None:
            base = im.copy()
        else:
            if im.size != base.size:
                im = im.resize(base.size, Image.NEAREST)
            base.alpha_composite(im)
    if base is None:
        return None
    return base.resize((ICON_SIZE, ICON_SIZE), Image.NEAREST)


def _render_single_item(zf: zipfile.ZipFile, names: set[str], short_id: str) -> Image.Image | None:
    # 1. Explicit special handlers
    if short_id == "shulker_box" or short_id.endswith("_shulker_box"):
        tex = _load_png(zf, names, f"assets/minecraft/textures/block/{short_id}.png")
        if tex is not None:
            return _render_iso_cube(tex, tex, tex, height_frac=1.0, size=ICON_SIZE, seam_band=True)

    if short_id == "chest":
        return _render_chest_icon(zf, names, "normal")
    if short_id == "trapped_chest":
        return _render_chest_icon(zf, names, "trapped")
    if short_id == "ender_chest":
        return _render_chest_icon(zf, names, "ender")

    if short_id.endswith("_bed"):
        color = short_id[:-4]
        return _render_bed_icon(color)

    if short_id.endswith("_banner"):
        color = short_id[:-7]
        return _render_banner_icon(color)

    if short_id == "shield":
        return _render_shield_icon()

    if short_id in ("player_head", "zombie_head", "skeleton_skull", "wither_skeleton_skull", "creeper_head", "dragon_head", "piglin_head"):
        im = _render_head_icon(zf, names, short_id)
        if im is not None:
            return im

    if short_id in ("compass", "recovery_compass", "clock"):
        alt = {"compass": "compass_16", "recovery_compass": "recovery_compass_16", "clock": "clock_00"}[short_id]
        im = _load_png(zf, names, f"assets/minecraft/textures/item/{alt}.png")
        if im is not None:
            return im.resize((ICON_SIZE, ICON_SIZE), Image.NEAREST)

    if short_id == "crossbow":
        im = _load_png(zf, names, "assets/minecraft/textures/item/crossbow_standby.png")
        if im is not None:
            return im.resize((ICON_SIZE, ICON_SIZE), Image.NEAREST)

    if short_id in ("potion", "splash_potion", "lingering_potion"):
        bottle = _load_png(zf, names, f"assets/minecraft/textures/item/{short_id}.png")
        overlay = _load_png(zf, names, "assets/minecraft/textures/item/potion_overlay.png")
        if bottle is not None:
            if overlay is not None:
                tinted = _tint_img(overlay, POTION_TINT)
                bottle = bottle.copy()
                bottle.alpha_composite(tinted)
            return bottle.resize((ICON_SIZE, ICON_SIZE), Image.NEAREST)

    if short_id == "tipped_arrow":
        base = _load_png(zf, names, "assets/minecraft/textures/item/tipped_arrow_base.png")
        head = _load_png(zf, names, "assets/minecraft/textures/item/tipped_arrow_head.png")
        if base is not None and head is not None:
            base = base.copy()
            base.alpha_composite(_tint_img(head, POTION_TINT))
            return base.resize((ICON_SIZE, ICON_SIZE), Image.NEAREST)

    if short_id in ("leather_helmet", "leather_chestplate", "leather_leggings", "leather_boots"):
        base = _load_png(zf, names, f"assets/minecraft/textures/item/{short_id}.png")
        ov = _load_png(zf, names, f"assets/minecraft/textures/item/{short_id}_overlay.png")
        if base is not None:
            out = _tint_img(base, LEATHER_TINT)
            if ov is not None:
                out.alpha_composite(ov)
            return out.resize((ICON_SIZE, ICON_SIZE), Image.NEAREST)

    if short_id == "grass_block":
        top = _load_png(zf, names, "assets/minecraft/textures/block/grass_block_top.png")
        side = _load_png(zf, names, "assets/minecraft/textures/block/grass_block_side.png")
        ov = _load_png(zf, names, "assets/minecraft/textures/block/grass_block_side_overlay.png")
        if top is not None and side is not None:
            top_t = _tint_img(top, GRASS_TINT)
            side_c = side.copy()
            if ov is not None:
                side_c.alpha_composite(_tint_img(ov, GRASS_TINT))
            return _render_iso_cube(top_t, side_c, side_c, height_frac=1.0, size=ICON_SIZE)

    if short_id == "water_bucket":
        im = _load_png(zf, names, "assets/minecraft/textures/item/water_bucket.png")
        if im is not None:
            return im.resize((ICON_SIZE, ICON_SIZE), Image.NEAREST)

    # 2. MC 1.21.8 assets/minecraft/items/{short_id}.json -> model chain
    item_def_path = f"assets/minecraft/items/{short_id}.json"
    model_ref: str | None = None
    if item_def_path in names:
        try:
            item_def = json.loads(zf.read(item_def_path).decode("utf-8"))
            model_ref = _unwrap_item_model(item_def.get("model"))
        except Exception:
            model_ref = None
    if not model_ref:
        if f"assets/minecraft/models/item/{short_id}.json" in names:
            model_ref = f"minecraft:item/{short_id}"
        elif f"assets/minecraft/models/block/{short_id}.json" in names:
            model_ref = f"minecraft:block/{short_id}"

    if model_ref:
        parents, textures = _load_model_chain(zf, names, model_ref)
        is_flat = bool(_resolve_tex_var(textures, ("layer0",))) or any(
            any(p == fp or p.startswith(fp) for fp in FLAT_PARENTS) for p in parents
        )
        # Prefer direct item texture if item model points to item/
        if is_flat:
            layers = []
            for lk in ("layer0", "layer1", "layer2"):
                ref = _resolve_tex_var(textures, (lk,))
                if ref:
                    layers.append(ref)
            if not layers:
                for lk in ("cross", "rail", "torch", "texture", "pane", "plant", "all", "particle"):
                    ref = _resolve_tex_var(textures, (lk,))
                    if ref:
                        layers.append(ref)
                        break
            if layers:
                im = _composite_layers(zf, names, layers, short_id)
                if im is not None:
                    return im

        # Isometric 3D block icon
        top_ref = _resolve_tex_var(textures, ("top", "up", "end", "all", "texture", "planks", "wool", "wall", "particle"))
        left_ref = _resolve_tex_var(textures, ("front", "north", "side", "all", "texture", "planks", "wool", "wall", "particle"))
        right_ref = _resolve_tex_var(textures, ("side", "east", "all", "texture", "planks", "wool", "wall", "particle"))
        if top_ref or left_ref or right_ref:
            top_im = _load_tex(zf, names, top_ref or left_ref or right_ref or "")
            left_im = _load_tex(zf, names, left_ref or top_ref or right_ref or "")
            right_im = _load_tex(zf, names, right_ref or left_ref or top_ref or "")
            if top_im is not None and left_im is not None and right_im is not None:
                for attr_ref, attr_name in ((top_ref, "top"), (left_ref, "left"), (right_ref, "right")):
                    tint = _needs_tint(short_id, attr_ref or "")
                    if tint:
                        if attr_name == "top":
                            top_im = _tint_img(top_im, tint)
                        elif attr_name == "left":
                            left_im = _tint_img(left_im, tint)
                        else:
                            right_im = _tint_img(right_im, tint)
                h_frac = 1.0
                if any(short_id.endswith(h) or short_id == h for h in SLAB_HINTS):
                    h_frac = 0.5
                elif any(short_id.endswith(h) or short_id == h for h in CARPET_HINTS) and short_id != "snow_block":
                    h_frac = 0.22
                elif any(short_id.endswith(h) for h in PLATE_HINTS):
                    h_frac = 0.22
                return _render_iso_cube(top_im, left_im, right_im, height_frac=h_frac, size=ICON_SIZE)

    # 3. Direct PNG fallback
    for p, as_cube in (
        (f"assets/minecraft/textures/item/{short_id}.png", False),
        (f"assets/minecraft/textures/block/{short_id}.png", True),
    ):
        im = _load_png(zf, names, p)
        if im is not None:
            tint = _needs_tint(short_id, p)
            if tint:
                im = _tint_img(im, tint)
            if as_cube:
                return _render_iso_cube(im, im, im, height_frac=1.0, size=ICON_SIZE)
            return im.resize((ICON_SIZE, ICON_SIZE), Image.NEAREST)

    return None


def extract_item_icons(
    project_root: Path,
    item_ids: set[str],
    out_dir: Path,
    force: bool = False,
) -> dict[str, Any]:
    """Extract icons for all referenced item IDs into out_dir/<short_id>.png."""
    jar_path = project_root / "tools" / "assets" / "minecraft.jar"
    out_dir.mkdir(parents=True, exist_ok=True)
    if not jar_path.is_file():
        print(f"  [warn] minecraft.jar not found at {jar_path}")
        return {"available": [], "missing": sorted(i.split(":")[-1] for i in item_ids), "total": len(item_ids)}

    available: set[str] = set()
    missing: list[str] = []
    short_ids = sorted({iid.split(":", 1)[-1] for iid in item_ids if iid})

    with zipfile.ZipFile(jar_path, "r") as zf:
        names = set(zf.namelist())
        created = 0
        for sid in short_ids:
            dst = out_dir / f"{sid}.png"
            if dst.is_file() and not force:
                available.add(sid)
                continue
            im = _render_single_item(zf, names, sid)
            if im is not None:
                im.save(dst, format="PNG", optimize=True)
                available.add(sid)
                created += 1
            else:
                missing.append(sid)

    print(
        f"[icons] Extracted {created} new icons ({len(available)}/{len(short_ids)} available, "
        f"{len(missing)} missing) -> {out_dir}"
    )
    if missing:
        print(f"  [icons] Missing sample: {missing[:20]}")
    return {
        "available": sorted(available),
        "missing": sorted(missing),
        "total": len(short_ids),
    }
