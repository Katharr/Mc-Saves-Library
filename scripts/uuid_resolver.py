"""UUID -> player nickname resolution with aliases, offline UUIDv3 case variants, online APIs, and bot detection."""

from __future__ import annotations
import hashlib
import json
import re
import uuid as uuid_mod
from pathlib import Path
from typing import Iterable

import requests

HEADERS = {"User-Agent": "Mc-Saves-Library/0.2 (local personal archive)"}

BOT_EXACT_NAMES = {
    "steve", "alex", "farmer", "farmer2", "zombie", "sand",
    "bot", "test", "afk",
}
BOT_NAME_PATTERNS = [
    re.compile(r"^(farmer|bot|afk|sand|zombie|pig|iron|gold|shell|enderman|mob|raid|tree)\d*$", re.I),
]


def offline_uuid(name: str) -> str:
    digest = bytearray(hashlib.md5(f"OfflinePlayer:{name}".encode("utf-8")).digest())
    digest[6] = (digest[6] & 0x0F) | 0x30
    digest[8] = (digest[8] & 0x3F) | 0x80
    return str(uuid_mod.UUID(bytes=bytes(digest))).lower()


def classify_is_bot(name: str, source: str, total_items: int, real_player_names: set[str], raw_uuid: str) -> bool:
    if source in ("alias", "local"):
        return False
    low = name.lower().strip()
    if low in real_player_names:
        return False
    if raw_uuid.startswith("00000000-0000-300"):
        return False
    if low in BOT_EXACT_NAMES:
        return True
    if any(p.match(low) for p in BOT_NAME_PATTERNS):
        return True
    if total_items == 0 and source in ("online", "offline"):
        return True
    return False


class UuidResolver:
    def __init__(
        self,
        cache_path: Path,
        candidate_names: Iterable[str] = (),
        uuid_aliases: dict[str, str] | None = None,
        real_player_names: Iterable[str] = (),
        online_lookup: bool = True,
    ):
        self.cache_path = cache_path
        self.online_lookup = online_lookup
        self.real_player_names = {str(n).strip().lower() for n in real_player_names if str(n).strip()}
        self.uuid_aliases = {str(k).lower().strip(): str(v).strip() for k, v in (uuid_aliases or {}).items() if str(v).strip()}
        self.cache: dict[str, dict] = {}
        if cache_path.exists():
            try:
                self.cache = json.loads(cache_path.read_text(encoding="utf-8"))
            except Exception:
                self.cache = {}

        self.offline_map: dict[str, str] = {}
        self.add_candidates(candidate_names)

    def add_candidates(self, names: Iterable[str]) -> None:
        for name in names:
            base = str(name).strip()
            if not base:
                continue
            for variant in (base, base.lower(), base.upper(), base.capitalize()):
                # Prefer original casing if not already stored
                u = offline_uuid(variant)
                if u not in self.offline_map or variant == base:
                    self.offline_map[u] = variant

    def set_aliases(self, aliases: dict[str, str]) -> None:
        self.uuid_aliases = {str(k).lower().strip(): str(v).strip() for k, v in aliases.items() if str(v).strip()}

    def save(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(self.cache, ensure_ascii=False, indent=2), encoding="utf-8")

    def resolve(self, raw_uuid: str, total_items: int = 0) -> dict:
        uid = raw_uuid.lower().strip()
        if uid in self.uuid_aliases:
            name = self.uuid_aliases[uid]
            return {"name": name, "source": "alias", "is_real": True, "is_bot": False}

        if uid == "local-player":
            return {"name": "单人玩家", "source": "local", "is_real": True, "is_bot": False}

        if uid in self.offline_map:
            name = self.offline_map[uid]
            is_bot = classify_is_bot(name, "offline-match", total_items, self.real_player_names, uid)
            res = {"name": name, "source": "offline-match", "is_real": not is_bot, "is_bot": is_bot}
            self.cache[uid] = {"name": name, "source": "offline-match"}
            return res

        cached = self.cache.get(uid)
        if cached and cached.get("source") in ("online", "v4-unresolved"):
            name = cached["name"]
            src = cached["source"]
            is_bot = classify_is_bot(name, src, total_items, self.real_player_names, uid)
            return {"name": name, "source": src, "is_real": not is_bot, "is_bot": is_bot}

        is_v4 = len(uid) == 36 and uid[14] == "4"
        if is_v4 and self.online_lookup:
            name = self._query_online(uid)
            if name:
                self.cache[uid] = {"name": name, "source": "online"}
                is_bot = classify_is_bot(name, "online", total_items, self.real_player_names, uid)
                return {"name": name, "source": "online", "is_real": not is_bot, "is_bot": is_bot}
            self.cache[uid] = {"name": f"玩家 ({uid[:8]})", "source": "v4-unresolved"}
            is_bot = total_items == 0
            return {"name": f"玩家 ({uid[:8]})", "source": "v4-unresolved", "is_real": not is_bot, "is_bot": is_bot}

        short = uid[:8]
        if uid.startswith("00000000-0000-300"):
            return {"name": f"PCL2离线玩家 ({short})", "source": "offline-pcl2", "is_real": True, "is_bot": False}
        is_bot = total_items == 0
        return {"name": f"离线/假人 ({short})", "source": "offline", "is_real": not is_bot, "is_bot": is_bot}

    def _query_online(self, uid: str) -> str | None:
        try:
            r = requests.get(f"https://playerdb.co/api/player/minecraft/{uid}", headers=HEADERS, timeout=5)
            if r.status_code == 200:
                data = r.json()
                if data.get("success") and data.get("data", {}).get("player", {}).get("username"):
                    return str(data["data"]["player"]["username"])
        except Exception:
            pass
        try:
            nodash = uid.replace("-", "")
            r = requests.get(
                f"https://sessionserver.mojang.com/session/minecraft/profile/{nodash}",
                headers=HEADERS,
                timeout=5,
            )
            if r.status_code == 200:
                data = r.json()
                if data.get("name"):
                    return str(data["name"])
        except Exception:
            pass
        return None
