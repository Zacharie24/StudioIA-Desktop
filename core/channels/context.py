"""Contexte de chaîne immuable pour une génération Studio IA.

Une génération ne doit jamais dépendre du compte global actif après son
lancement : l'utilisateur peut changer de profil dans une autre page pendant
que le rendu continue.  Ce module résout donc le profil une fois, puis les
appels suivants travaillent avec l'instantané enregistré dans ``project.json``.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from core import paths
from core.profiles.content_profiles import normalize_content_type
from .channel_manager import get_channel_manager


def active_channel(channel_id: str = "") -> dict[str, Any]:
    """Retourne le profil demandé ou le profil de chaîne actuellement actif."""
    manager = get_channel_manager()
    requested = str(channel_id or "").strip()
    if requested:
        found = manager.get(requested)
        if found:
            return found
    config = paths.lire_config()
    configured = manager.get(str(config.get("active_channel_id") or ""))
    return configured or manager.default() or {}


def channel_language(channel: dict[str, Any], fallback: str = "fr") -> str:
    languages = channel.get("languages") if isinstance(channel, dict) else []
    if isinstance(languages, str):
        languages = [languages]
    language = str((languages or [fallback])[0] or fallback).strip().lower()
    return "ht" if language.startswith("ht") else "en" if language.startswith("en") else "fr"


def channel_content_type(channel: dict[str, Any], fallback: str = "general") -> str:
    profiles = channel.get("content_profiles") if isinstance(channel, dict) else []
    if isinstance(profiles, str):
        profiles = [profiles]
    return normalize_content_type((profiles or [fallback])[0])


def publication_targets(raw: Any, channel: dict[str, Any], *, default_youtube: bool = False) -> dict[str, dict[str, Any]]:
    """Normalise les trois destinations sans jamais lire le compte actif global."""
    raw = raw if isinstance(raw, dict) else {}
    result: dict[str, dict[str, Any]] = {}
    defaults = {
        "youtube": str(channel.get("youtube_account_id") or ""),
        "tiktok": str(channel.get("tiktok_account_id") or ""),
        # Facebook n'est pas encore un champ de profil historique ; conserver
        # la cible explicitement choisie dans le formulaire.
        "facebook": str(channel.get("facebook_account_id") or ""),
    }
    for platform in ("youtube", "tiktok", "facebook"):
        item = raw.get(platform) if isinstance(raw.get(platform), dict) else {}
        enabled = bool(item.get("enabled", default_youtube if platform == "youtube" else False))
        result[platform] = {
            "enabled": enabled,
            "account_id": str(item.get("account_id") or defaults[platform] or "").strip(),
        }
    return result


def channel_snapshot(channel: dict[str, Any]) -> dict[str, Any]:
    """Sous-ensemble non sensible, persistant et utile à une reprise."""
    if not isinstance(channel, dict):
        return {}
    keys = (
        "id", "name", "languages", "content_profiles", "youtube_account_id",
        "youtube_channel_id", "tiktok_account_id", "facebook_account_id",
        "output_root", "default_voice_id", "visual_mode",
    )
    return {key: deepcopy(channel.get(key)) for key in keys if key in channel}
