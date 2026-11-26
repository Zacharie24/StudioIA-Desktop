# -*- coding: utf-8 -*-
"""Comptes YouTube locaux, séparés des profils éditoriaux de chaînes.

Un profil de chaîne indique *quel* univers éditorial utiliser.  Un compte
OAuth indique *sur quel compte Google* une action YouTube est effectuée.  Les
deux ne doivent jamais partager un token par accident.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from core.paths import DATA_DIR
from modules.automation.job_state import atomic_write_json


ROOT = DATA_DIR / "data" / "youtube_oauth"
ACCOUNTS_PATH = ROOT / "accounts.json"


def slug(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "_", (value or "").lower()).strip("_")
    return value[:48] or "youtube_account"


def token_path(account_id: str = "") -> Path:
    """Chemin du token. Le compte historique reste strictement compatible."""
    account_id = str(account_id or "").strip()
    if not account_id or account_id == "default":
        return ROOT / "token.json"
    return ROOT / "accounts" / slug(account_id) / "token.json"


def _load() -> dict[str, Any]:
    try:
        value = json.loads(ACCOUNTS_PATH.read_text(encoding="utf-8"))
        if isinstance(value.get("accounts"), dict):
            accounts = value["accounts"]
            if "default" not in accounts:
                accounts["default"] = {"id": "default", "name": "Chaîne principale"}
            active = str(value.get("active_account_id") or "").strip()
            if active not in accounts:
                active = "default" if "default" in accounts else next(iter(accounts))
            value["version"] = max(int(value.get("version") or 1), 2)
            value["active_account_id"] = active
            return value
    except (OSError, ValueError, TypeError):
        pass
    return {"version": 2, "active_account_id": "default", "accounts": {"default": {"id": "default", "name": "Chaîne principale"}}}


def active_account_id() -> str:
    """Compte OAuth choisi comme compte YouTube global de StudioIA."""
    return str(_load().get("active_account_id") or "default")


def set_active_account(account_id: str) -> str:
    """Sélectionne explicitement le compte actif sans modifier ses jetons."""
    data = _load()
    account_id = str(account_id or "").strip()
    if account_id not in data["accounts"]:
        raise KeyError("Compte YouTube inconnu.")
    data["active_account_id"] = account_id
    data["version"] = max(int(data.get("version") or 1), 2)
    ACCOUNTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(ACCOUNTS_PATH, data)
    return account_id


def list_accounts() -> list[dict[str, Any]]:
    data = _load()
    result = []
    for account in data["accounts"].values():
        item = dict(account)
        item["token_path"] = str(token_path(item.get("id")))
        item["configured"] = token_path(item.get("id")).exists()
        result.append(item)
    return sorted(result, key=lambda item: (item.get("id") != "default", item.get("name", "").lower()))


def create_account(name: str, account_id: str = "") -> dict[str, Any]:
    data = _load()
    base = slug(account_id or name)
    candidate, suffix = base, 2
    while candidate in data["accounts"]:
        candidate = f"{base}_{suffix}"
        suffix += 1
    account = {"id": candidate, "name": str(name or candidate).strip()[:100]}
    data["accounts"][candidate] = account
    ACCOUNTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(ACCOUNTS_PATH, data)
    return account
