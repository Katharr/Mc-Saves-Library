"""Item / enchantment naming, legacy 2011 Beta numeric ID mapping, and text component decoding."""

from __future__ import annotations
import json
import re
from pathlib import Path
from typing import Any

_OFFICIAL_ZH_CN: dict[str, str] | None = None


def _get_official_zh_cn() -> dict[str, str]:
    global _OFFICIAL_ZH_CN
    if _OFFICIAL_ZH_CN is None:
        zh_path = Path(__file__).resolve().parent.parent / "tools" / "assets" / "zh_cn.json"
        if zh_path.is_file():
            try:
                _OFFICIAL_ZH_CN = json.loads(zh_path.read_text(encoding="utf-8"))
            except Exception:
                _OFFICIAL_ZH_CN = {}
        else:
            _OFFICIAL_ZH_CN = {}
    return _OFFICIAL_ZH_CN

# Legacy pre-1.7 (Beta 1.8 / 1.1) numeric ID -> minecraft namespaced ID
LEGACY_ITEM_IDS: dict[int, str] = {
    1: "minecraft:stone",
    2: "minecraft:grass_block",
    3: "minecraft:dirt",
    4: "minecraft:cobblestone",
    5: "minecraft:oak_planks",
    6: "minecraft:oak_sapling",
    7: "minecraft:bedrock",
    8: "minecraft:water",
    9: "minecraft:water",
    10: "minecraft:lava",
    11: "minecraft:lava",
    12: "minecraft:sand",
    13: "minecraft:gravel",
    14: "minecraft:gold_ore",
    15: "minecraft:iron_ore",
    16: "minecraft:coal_ore",
    17: "minecraft:oak_log",
    18: "minecraft:oak_leaves",
    20: "minecraft:glass",
    24: "minecraft:sandstone",
    26: "minecraft:red_bed",
    35: "minecraft:white_wool",
    37: "minecraft:dandelion",
    38: "minecraft:poppy",
    39: "minecraft:brown_mushroom",
    40: "minecraft:red_mushroom",
    41: "minecraft:gold_block",
    42: "minecraft:iron_block",
    43: "minecraft:stone_slab",
    44: "minecraft:stone_slab",
    45: "minecraft:bricks",
    46: "minecraft:tnt",
    47: "minecraft:bookshelf",
    48: "minecraft:mossy_cobblestone",
    49: "minecraft:obsidian",
    50: "minecraft:torch",
    53: "minecraft:oak_stairs",
    54: "minecraft:chest",
    56: "minecraft:diamond_ore",
    57: "minecraft:diamond_block",
    58: "minecraft:crafting_table",
    59: "minecraft:wheat",
    60: "minecraft:farmland",
    61: "minecraft:furnace",
    62: "minecraft:furnace",
    63: "minecraft:oak_sign",
    64: "minecraft:oak_door",
    65: "minecraft:ladder",
    66: "minecraft:rail",
    67: "minecraft:cobblestone_stairs",
    70: "minecraft:stone_pressure_plate",
    72: "minecraft:oak_pressure_plate",
    73: "minecraft:redstone_ore",
    78: "minecraft:snow",
    79: "minecraft:ice",
    80: "minecraft:snow_block",
    81: "minecraft:cactus",
    82: "minecraft:clay",
    83: "minecraft:sugar_cane",
    85: "minecraft:oak_fence",
    86: "minecraft:pumpkin",
    87: "minecraft:netherrack",
    88: "minecraft:soul_sand",
    89: "minecraft:glowstone",
    91: "minecraft:jack_o_lantern",
    95: "minecraft:locked_chest",
    96: "minecraft:oak_trapdoor",
    98: "minecraft:stone_bricks",
    101: "minecraft:iron_bars",
    102: "minecraft:glass_pane",
    103: "minecraft:melon",
    106: "minecraft:vine",
    107: "minecraft:oak_fence_gate",
    110: "minecraft:mycelium",
    256: "minecraft:iron_shovel",
    257: "minecraft:iron_pickaxe",
    258: "minecraft:iron_axe",
    259: "minecraft:flint_and_steel",
    260: "minecraft:apple",
    261: "minecraft:bow",
    262: "minecraft:arrow",
    263: "minecraft:coal",
    264: "minecraft:diamond",
    265: "minecraft:iron_ingot",
    266: "minecraft:gold_ingot",
    267: "minecraft:iron_sword",
    268: "minecraft:wooden_sword",
    269: "minecraft:wooden_shovel",
    270: "minecraft:wooden_pickaxe",
    271: "minecraft:wooden_axe",
    272: "minecraft:stone_sword",
    273: "minecraft:stone_shovel",
    274: "minecraft:stone_pickaxe",
    275: "minecraft:stone_axe",
    276: "minecraft:diamond_sword",
    277: "minecraft:diamond_shovel",
    278: "minecraft:diamond_pickaxe",
    279: "minecraft:diamond_axe",
    280: "minecraft:stick",
    281: "minecraft:bowl",
    282: "minecraft:mushroom_stew",
    283: "minecraft:golden_sword",
    287: "minecraft:string",
    288: "minecraft:feather",
    289: "minecraft:gunpowder",
    290: "minecraft:wooden_hoe",
    291: "minecraft:stone_hoe",
    292: "minecraft:iron_hoe",
    293: "minecraft:diamond_hoe",
    295: "minecraft:wheat_seeds",
    296: "minecraft:wheat",
    297: "minecraft:bread",
    298: "minecraft:leather_helmet",
    299: "minecraft:leather_chestplate",
    300: "minecraft:leather_leggings",
    301: "minecraft:leather_boots",
    306: "minecraft:iron_helmet",
    307: "minecraft:iron_chestplate",
    308: "minecraft:iron_leggings",
    309: "minecraft:iron_boots",
    310: "minecraft:diamond_helmet",
    311: "minecraft:diamond_chestplate",
    312: "minecraft:diamond_leggings",
    313: "minecraft:diamond_boots",
    318: "minecraft:flint",
    319: "minecraft:porkchop",
    320: "minecraft:cooked_porkchop",
    322: "minecraft:golden_apple",
    323: "minecraft:oak_sign",
    324: "minecraft:oak_door",
    325: "minecraft:bucket",
    326: "minecraft:water_bucket",
    327: "minecraft:lava_bucket",
    331: "minecraft:redstone",
    332: "minecraft:snowball",
    334: "minecraft:leather",
    335: "minecraft:milk_bucket",
    337: "minecraft:clay_ball",
    338: "minecraft:sugar_cane",
    339: "minecraft:paper",
    340: "minecraft:book",
    341: "minecraft:slime_ball",
    344: "minecraft:egg",
    345: "minecraft:compass",
    346: "minecraft:fishing_rod",
    347: "minecraft:clock",
    348: "minecraft:glowstone_dust",
    349: "minecraft:cod",
    350: "minecraft:cooked_cod",
    351: "minecraft:dye",
    352: "minecraft:bone",
    353: "minecraft:sugar",
    354: "minecraft:cake",
    355: "minecraft:red_bed",
    357: "minecraft:cookie",
    359: "minecraft:shears",
    360: "minecraft:melon_slice",
    361: "minecraft:pumpkin_seeds",
    362: "minecraft:melon_seeds",
    363: "minecraft:beef",
    364: "minecraft:cooked_beef",
    367: "minecraft:rotten_flesh",
    368: "minecraft:ender_pearl",
}

ITEM_NAMES_ZH: dict[str, str] = {
    # Weapons & tools
    "netherite_sword": "下界合金剑",
    "diamond_sword": "钻石剑",
    "iron_sword": "铁剑",
    "golden_sword": "金剑",
    "stone_sword": "石剑",
    "wooden_sword": "木剑",
    "netherite_pickaxe": "下界合金镐",
    "diamond_pickaxe": "钻石镐",
    "iron_pickaxe": "铁镐",
    "golden_pickaxe": "金镐",
    "stone_pickaxe": "石镐",
    "wooden_pickaxe": "木镐",
    "netherite_axe": "下界合金斧",
    "diamond_axe": "钻石斧",
    "iron_axe": "铁斧",
    "stone_axe": "石斧",
    "wooden_axe": "木斧",
    "netherite_shovel": "下界合金锹",
    "diamond_shovel": "钻石锹",
    "iron_shovel": "铁锹",
    "netherite_hoe": "下界合金锄",
    "diamond_hoe": "钻石锄",
    "iron_hoe": "铁锄",
    "mace": "重锤",
    "trident": "三叉戟",
    "bow": "弓",
    "crossbow": "弩",
    "shield": "盾牌",
    "shears": "剪刀",
    "flint_and_steel": "打火石",
    "fishing_rod": "钓鱼竿",
    "spyglass": "望远镜",
    "brush": "刷子",
    "wind_charge": "风弹",
    # Armor & wearables
    "netherite_helmet": "下界合金头盔",
    "netherite_chestplate": "下界合金胸甲",
    "netherite_leggings": "下界合金护腿",
    "netherite_boots": "下界合金靴子",
    "diamond_helmet": "钻石头盔",
    "diamond_chestplate": "钻石胸甲",
    "diamond_leggings": "钻石护腿",
    "diamond_boots": "钻石靴子",
    "iron_helmet": "铁头盔",
    "iron_chestplate": "铁胸甲",
    "iron_leggings": "铁护腿",
    "iron_boots": "铁靴子",
    "golden_helmet": "金头盔",
    "golden_chestplate": "金胸甲",
    "golden_leggings": "金护腿",
    "golden_boots": "金靴子",
    "chainmail_helmet": "锁链头盔",
    "chainmail_chestplate": "锁链胸甲",
    "chainmail_leggings": "锁链护腿",
    "chainmail_boots": "锁链靴子",
    "turtle_helmet": "海龟壳",
    "elytra": "鞘翅",
    # Valuable / survival essentials
    "totem_of_undying": "不死图腾",
    "firework_rocket": "烟花火箭",
    "ender_pearl": "末影珍珠",
    "ender_eye": "末影之眼",
    "ender_chest": "末影箱",
    "enchanted_golden_apple": "附魔金苹果",
    "golden_apple": "金苹果",
    "golden_carrot": "金胡萝卜",
    "cooked_beef": "牛排",
    "cooked_porkchop": "熟猪排",
    "bread": "面包",
    "nether_star": "下界之星",
    "beacon": "信标",
    "dragon_egg": "龙蛋",
    "dragon_head": "龙首",
    "heavy_core": "沉重核心",
    "netherite_ingot": "下界合金锭",
    "netherite_block": "下界合金块",
    "netherite_scrap": "下界合金碎片",
    "ancient_debris": "远古残骸",
    "netherite_upgrade_smithing_template": "下界合金升级模板",
    "diamond": "钻石",
    "diamond_block": "钻石块",
    "emerald": "绿宝石",
    "emerald_block": "绿宝石块",
    "iron_ingot": "铁锭",
    "iron_block": "铁块",
    "gold_ingot": "金锭",
    "gold_block": "金块",
    "raw_iron_block": "粗铁块",
    "raw_gold_block": "粗金块",
    "copper_ingot": "铜锭",
    "redstone": "红石粉",
    "redstone_block": "红石块",
    "lapis_lazuli": "青金石",
    "coal": "煤炭",
    "coal_block": "煤炭块",
    "quartz": "下界石英",
    "amethyst_shard": "紫水晶碎片",
    "blaze_rod": "烈焰棒",
    "ghast_tear": "恶魂之泪",
    "shulker_shell": "潜影壳",
    "sponge": "海绵",
    "wet_sponge": "湿海绵",
    "torch": "火把",
    "lantern": "灯笼",
    "water_bucket": "水桶",
    "lava_bucket": "熔岩桶",
    "powder_snow_bucket": "细雪桶",
    "bucket": "铁桶",
    "bundle": "收纳袋",
    "arrow": "箭",
    "spectral_arrow": "光灵箭",
    "tipped_arrow": "药箭",
    "experience_bottle": "附魔之瓶",
    "enchanted_book": "附魔书",
    "book": "书",
    "writable_book": "书与笔",
    "written_book": "成书",
    "name_tag": "命名牌",
    "saddle": "鞍",
    "lead": "拴绳",
    "compass": "指南针",
    "recovery_compass": "追溯指针",
    "clock": "时钟",
    "map": "地图",
    "filled_map": "已绘制地图",
    "chest": "箱子",
    "barrel": "木桶",
    "hopper": "漏斗",
    "piston": "活塞",
    "sticky_piston": "黏性活塞",
    "observer": "侦测器",
    "slime_block": "黏液块",
    "honey_block": "蜂蜜块",
    "obsidian": "黑曜石",
    "crying_obsidian": "哭泣的黑曜石",
    "tnt": "TNT",
    "crafting_table": "工作台",
    "furnace": "熔炉",
    "anvil": "铁砧",
    "scaffolding": "脚手架",
    "rail": "铁轨",
    "powered_rail": "动力铁轨",
    "minecart": "矿车",
    "chest_minecart": "运输矿车",
    "hopper_minecart": "漏斗矿车",
    "cobblestone": "圆石",
    "stone": "石头",
    "deepslate": "深板岩",
    "cobbled_deepslate": "深板岩圆石",
    "dirt": "泥土",
    "sand": "沙子",
    "gravel": "沙砾",
    "glass": "玻璃",
    "ice": "冰",
    "packed_ice": "浮冰",
    "blue_ice": "蓝冰",
    "netherrack": "下界岩",
    "soul_sand": "灵魂沙",
    "glowstone": "荧石",
    "end_stone": "末地石",
    "bone": "骨头",
    "bone_meal": "骨粉",
    "gunpowder": "火药",
    "string": "线",
    "slime_ball": "黏液球",
    "leather": "皮革",
    "paper": "纸",
    "oak_log": "橡木原木",
    "spruce_log": "云杉原木",
    "birch_log": "白桦原木",
    "dark_oak_log": "深色橡木原木",
    "oak_planks": "橡木木板",
    "spruce_planks": "云杉木板",
    "oak_sapling": "橡树树苗",
    "spruce_sapling": "云杉树苗",
    "cactus": "仙人掌",
    "sugar_cane": "甘蔗",
    "pumpkin": "南瓜",
    "melon_slice": "西瓜片",
    "wheat_seeds": "小麦种子",
    "wheat": "小麦",
    "white_bed": "白色床",
    "red_bed": "红色床",
    "potion": "药水",
    "splash_potion": "喷溅型药水",
    "lingering_potion": "滞留型药水",
    "ominous_bottle": "不祥之瓶",
    "ominous_trial_key": "不祥试炼钥匙",
    "trial_key": "试炼钥匙",
    "echo_shard": "回响碎片",
    "nether_wart": "下界疣",
    "music_disc_pigstep": "唱片 Pigstep",
    "wither_skeleton_skull": "凋灵骷髅头颅",
    "oak_boat": "橡木船",
    "spruce_boat": "云杉船",
}

COLOR_PREFIX_ZH: dict[str, str] = {
    "white": "白色",
    "orange": "橙色",
    "magenta": "品红色",
    "light_blue": "淡蓝色",
    "yellow": "黄色",
    "lime": "黄绿色",
    "pink": "粉红色",
    "gray": "灰色",
    "light_gray": "淡灰色",
    "cyan": "青色",
    "purple": "紫色",
    "blue": "蓝色",
    "brown": "棕色",
    "green": "绿色",
    "red": "红色",
    "black": "黑色",
}

ENCHANT_NAMES_ZH: dict[str, str] = {
    "protection": "保护",
    "fire_protection": "火焰保护",
    "feather_falling": "摔落缓冲",
    "blast_protection": "爆炸保护",
    "projectile_protection": "弹射物保护",
    "respiration": "水下呼吸",
    "aqua_affinity": "水下速掘",
    "thorns": "荆棘",
    "depth_strider": "深海探索者",
    "frost_walker": "冰霜行者",
    "soul_speed": "灵魂疾行",
    "swift_sneak": "迅捷潜行",
    "binding_curse": "绑定诅咒",
    "vanishing_curse": "消失诅咒",
    "sharpness": "锋利",
    "smite": "亡灵杀手",
    "bane_of_arthropods": "节肢杀手",
    "knockback": "击退",
    "fire_aspect": "火焰附加",
    "looting": "抢夺",
    "sweeping_edge": "横扫之刃",
    "sweeping": "横扫之刃",
    "efficiency": "效率",
    "silk_touch": "精准采集",
    "unbreaking": "耐久",
    "fortune": "时运",
    "power": "力量",
    "punch": "冲击",
    "flame": "火矢",
    "infinity": "无限",
    "luck_of_the_sea": "海之眷顾",
    "lure": "饵钓",
    "loyalty": "忠诚",
    "impaling": "穿刺",
    "riptide": "激流",
    "channeling": "引雷",
    "multishot": "多重射击",
    "quick_charge": "快速装填",
    "piercing": "穿透",
    "mending": "经验修补",
    "density": "致密",
    "breach": "破甲",
    "wind_burst": "风爆",
}

ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI", 7: "VII", 8: "VIII", 9: "IX", 10: "X"}


def normalize_item_id(raw_id: Any) -> str:
    if isinstance(raw_id, (int,)):
        return LEGACY_ITEM_IDS.get(int(raw_id), f"legacy:{int(raw_id)}")
    s = str(raw_id)
    if s.isdigit():
        return LEGACY_ITEM_IDS.get(int(s), f"legacy:{s}")
    if ":" not in s:
        return f"minecraft:{s}"
    return s


def item_display_name(item_id: str) -> str:
    ns, _, short = item_id.partition(":")
    if not short:
        short = ns
        ns = "minecraft"
    if ns == "minecraft":
        zh = _get_official_zh_cn()
        for key in (f"item.minecraft.{short}", f"block.minecraft.{short}"):
            if key in zh:
                return zh[key]
    if short == "shulker_box":
        return "潜影盒"
    if short.endswith("_shulker_box"):
        prefix = short[: -len("_shulker_box")]
        return f"{COLOR_PREFIX_ZH.get(prefix, prefix)}潜影盒"
    if short in ITEM_NAMES_ZH:
        return ITEM_NAMES_ZH[short]
    for color, czh in COLOR_PREFIX_ZH.items():
        if short.startswith(color + "_"):
            rest = short[len(color) + 1 :]
            if rest == "bed":
                return f"{czh}床"
            if rest == "wool":
                return f"{czh}羊毛"
            if rest == "concrete":
                return f"{czh}混凝土"
            if rest == "terracotta":
                return f"{czh}陶瓦"
            if rest == "stained_glass":
                return f"{czh}染色玻璃"
            if rest == "carpet":
                return f"{czh}地毯"
            if rest == "banner":
                return f"{czh}旗帜"
    if ns == "legacy":
        return f"旧版物品 #{short}"
    return short.replace("_", " ").title()


def enchant_display(ench_id: str, level: int) -> str:
    short = ench_id.split(":")[-1]
    zh = _get_official_zh_cn()
    name = zh.get(f"enchantment.minecraft.{short}") or ENCHANT_NAMES_ZH.get(short, short.replace("_", " ").title())
    if short in ("mending", "silk_touch", "infinity", "flame", "aqua_affinity", "channeling", "multishot"):
        return name if level == 1 else f"{name} {ROMAN.get(level, str(level))}"
    return f"{name} {ROMAN.get(level, str(level))}"


def extract_text_component(raw: Any) -> str:
    """Parse MC JSON text component, compound text tag, or plain string into plain text."""
    if raw is None:
        return ""
    if isinstance(raw, dict):
        parts = []
        if "text" in raw:
            parts.append(str(raw["text"]))
        if "extra" in raw and isinstance(raw["extra"], list):
            for e in raw["extra"]:
                parts.append(extract_text_component(e))
        return "".join(parts).strip()
    s = str(raw).strip()
    if not s:
        return ""
    if s.startswith("{") or s.startswith("[") or (s.startswith('"') and s.endswith('"')):
        try:
            obj = json.loads(s)
            if isinstance(obj, str):
                return obj.strip()
            if isinstance(obj, dict):
                return extract_text_component(obj)
            if isinstance(obj, list):
                return "".join(extract_text_component(x) for x in obj).strip()
        except Exception:
            pass
    # Strip legacy § formatting codes
    return re.sub(r"§[0-9a-fk-or]", "", s).strip()
