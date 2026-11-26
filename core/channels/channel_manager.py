# -*- coding: utf-8 -*-
"""Gestion locale, atomique et sans secret des profils de chaînes.

Les jetons OAuth ne sont jamais enregistrés ici. ``youtube_account_id`` est
uniquement une référence vers le coffre OAuth existant/futur.
"""

from __future__ import annotations

import re
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core import paths
from modules.automation.job_state import atomic_write_json


STORE_PATH = paths.DATA_DIR / "data" / "channels" / "channels.json"
ALLOWED_VISUAL_MODES = {"images", "videos", "mix", "intelligent"}


def _slug(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "_", (value or "").strip().lower()).strip("_")
    return value[:48] or "channel"


def _empty_store() -> dict[str, Any]:
    return {"version": 1, "default_channel_id": "", "channels": {}}


class ChannelManager:
    def __init__(self, store_path: str | Path | None = None):
        self.store_path = Path(store_path) if store_path else STORE_PATH

    def _load(self) -> dict[str, Any]:
        try:
            import json
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
            if isinstance(data.get("channels"), dict):
                return data
        except (OSError, ValueError, TypeError):
            pass
        return _empty_store()

    def _save(self, data: dict[str, Any]) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.store_path, data)

    def list(self) -> list[dict[str, Any]]:
        data = self._load()
        default_id = data.get("default_channel_id", "")
        result = []
        for channel in data["channels"].values():
            item = deepcopy(channel)
            item["is_default"] = item.get("id") == default_id
            result.append(item)
        return sorted(result, key=lambda item: (not item["is_default"], item.get("name", "").lower()))

    def get(self, channel_id: str) -> dict[str, Any] | None:
        channel = self._load()["channels"].get(str(channel_id or ""))
        return deepcopy(channel) if channel else None

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = self._load()
        requested_id = _slug(str(payload.get("id") or payload.get("name") or "channel"))
        channel_id = requested_id
        suffix = 2
        while channel_id in data["channels"]:
            channel_id = f"{requested_id}_{suffix}"
            suffix += 1
        channel = self._normalize(payload, channel_id)
        data["channels"][channel_id] = channel
        if not data.get("default_channel_id"):
            data["default_channel_id"] = channel_id
        self._save(data)
        return deepcopy(channel)

    def update(self, channel_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        data = self._load()
        if channel_id not in data["channels"]:
            raise KeyError(f"Chaîne inconnue : {channel_id}")
        merged = {**data["channels"][channel_id], **payload}
        channel = self._normalize(merged, channel_id)
        data["channels"][channel_id] = channel
        self._save(data)
        return deepcopy(channel)

    def delete(self, channel_id: str) -> bool:
        data = self._load()
        if channel_id not in data["channels"]:
            return False
        del data["channels"][channel_id]
        if data.get("default_channel_id") == channel_id:
            data["default_channel_id"] = next(iter(data["channels"]), "")
        self._save(data)
        return True

    def set_default(self, channel_id: str) -> None:
        data = self._load()
        if channel_id not in data["channels"]:
            raise KeyError(f"Chaîne inconnue : {channel_id}")
        data["default_channel_id"] = channel_id
        self._save(data)

    def default(self) -> dict[str, Any] | None:
        data = self._load()
        return self.get(data.get("default_channel_id", ""))

    @staticmethod
    def _normalize(payload: dict[str, Any], channel_id: str) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        visual_mode = str(payload.get("visual_mode") or "mix")
        if visual_mode not in ALLOWED_VISUAL_MODES:
            visual_mode = "mix"
        languages = payload.get("languages") or [payload.get("language") or "fr"]
        if isinstance(languages, str):
            languages = [part.strip() for part in languages.split(",") if part.strip()]
        content_profiles = payload.get("content_profiles") or ["prayer"]
        if isinstance(content_profiles, str):
            content_profiles = [part.strip() for part in content_profiles.split(",") if part.strip()]
        return {
            "id": channel_id,
            "name": str(payload.get("name") or channel_id).strip()[:100],
            "description": str(payload.get("description") or "").strip()[:500],
            "languages": list(dict.fromkeys(str(v) for v in languages if str(v).strip())),
            "content_profiles": list(dict.fromkeys(str(v) for v in content_profiles if str(v).strip())),
            "default_voice_id": str(payload.get("default_voice_id") or "3"),
            "music_style": str(payload.get("music_style") or "discret"),
            "visual_mode": visual_mode,
            "branding": dict(payload.get("branding") or {}),
            "subtitle_style": dict(payload.get("subtitle_style") or {}),
            "thumbnail_style": str(payload.get("thumbnail_style") or "auto"),
            "visual_sources": list(payload.get("visual_sources") or ["pexels", "pixabay"]),
            "youtube_account_id": str(payload.get("youtube_account_id") or ""),
            "youtube_channel_id": str(payload.get("youtube_channel_id") or ""),
            "tiktok_account_id": str(payload.get("tiktok_account_id") or ""),
            "facebook_account_id": str(payload.get("facebook_account_id") or ""),
            "output_root": str(payload.get("output_root") or ""),
            "created_at": str(payload.get("created_at") or now),
            "updated_at": now,
        }


_manager: ChannelManager | None = None


def get_channel_manager() -> ChannelManager:
    global _manager
    if _manager is None:
        _manager = ChannelManager()
    return _manager
