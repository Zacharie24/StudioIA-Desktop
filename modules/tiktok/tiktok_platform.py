# -*- coding: utf-8 -*-
"""Intégration locale TikTok : OAuth, aperçu et publication explicite.

Les secrets et jetons restent hors des projets, dans le coffre local data/.
Cette couche ne publie jamais automatiquement : une publication nécessite
toujours un appel explicite de l'interface ou du planificateur approuvé.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import requests

from core.paths import DATA_DIR, lire_config
from modules.automation.job_state import atomic_write_json

ROOT = DATA_DIR / "data" / "tiktok_oauth"
ACCOUNTS = ROOT / "accounts.json"
AUTHORIZE = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
API = "https://open.tiktokapis.com"
TOKEN_SAFETY_SECONDS = 300
# TikTok accepte des tranches de 5 à 64 Mio. Un MP4 plus petit que 5 Mio
# est tout de même un unique *dernier* morceau de la tranche minimale.
# Le corps HTTP conserve bien sûr sa taille réelle.
MIN_UPLOAD_CHUNK_SIZE = 5 * 1024 * 1024
UPLOAD_CHUNK_SIZE = 10 * 1024 * 1024


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (value or "").lower()).strip("_")[:48] or "tiktok_account"


def _load() -> dict:
    try:
        data = json.loads(ACCOUNTS.read_text(encoding="utf-8"))
        if isinstance(data.get("accounts"), dict):
            return data
    except (OSError, ValueError, TypeError):
        pass
    return {"version": 2, "accounts": {}}


def _save(data: dict) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    atomic_write_json(ACCOUNTS, data)


def token_path(account_id: str) -> Path:
    return ROOT / "accounts" / _slug(account_id) / "token.json"


def publications_path(account_id: str) -> Path:
    return ROOT / "accounts" / _slug(account_id) / "publications.json"


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return default


def _config() -> dict:
    cfg = lire_config()
    return {
        "client_key": str(cfg.get("tiktok_client_key") or "").strip(),
        "client_secret": str(cfg.get("tiktok_client_secret") or "").strip(),
        "redirect_uri": str(cfg.get("tiktok_redirect_uri") or "http://127.0.0.1:8080/api/tiktok/oauth/callback").strip(),
    }


def create_account(name: str) -> dict:
    data = _load(); base = _slug(name); account_id = base; n = 2
    while account_id in data["accounts"]:
        account_id = f"{base}_{n}"; n += 1
    account = {"id": account_id, "name": str(name or account_id).strip()[:100], "created_at": int(time.time())}
    data["accounts"][account_id] = account; _save(data)
    return account


def _token(account_id: str) -> dict:
    return _read_json(token_path(account_id), {})


def _save_token(account_id: str, data: dict) -> None:
    target = token_path(account_id); target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(target, data)


def status(account_id: str = "") -> dict:
    cfg = _config(); path = token_path(account_id) if account_id else None
    if not cfg["client_key"] or not cfg["client_secret"]:
        return {"configured": False, "message": "Client key et Client secret TikTok Developer requis."}
    if not account_id or not path or not path.exists():
        return {"configured": False, "message": "Compte TikTok non connecté."}
    data = _token(account_id)
    if not data:
        return {"configured": False, "message": "Jeton TikTok illisible."}
    valid = float(data.get("expires_at") or 0) > time.time()
    scopes = [s.strip() for s in str(data.get("scope") or "").split(",") if s.strip()]
    return {"configured": True, "token_valid": valid, "refresh_token_present": bool(data.get("refresh_token")),
            "scopes": scopes, "open_id": str(data.get("open_id") or ""),
            "message": "Connecté" if valid else "Jeton à renouveler"}


def list_accounts() -> list[dict]:
    result = []
    for account in _load()["accounts"].values():
        item = dict(account); item["status"] = status(item["id"]); result.append(item)
    return sorted(result, key=lambda item: item["name"].lower())


def authorization_url(account_id: str) -> str:
    cfg = _config()
    if not cfg["client_key"] or not cfg["client_secret"]:
        raise ValueError("Configure la Client key et le Client secret TikTok Developer d’abord.")
    if account_id not in _load()["accounts"]:
        raise ValueError("Compte TikTok inconnu.")
    verifier = secrets.token_urlsafe(64)[:96]
    # TikTok Desktop exige SHA-256 encodé en hexadécimal (et non base64url).
    challenge = hashlib.sha256(verifier.encode("utf-8")).hexdigest()
    state = secrets.token_urlsafe(32)
    state_path = ROOT / "pending" / f"{_slug(account_id)}.json"; state_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(state_path, {"state": state, "verifier": verifier, "created_at": time.time()})
    # Ces deux droits correspondent exactement à la demande TikTok en cours.
    # Ne jamais demander des scopes non soumis (stats, liste de vidéos,
    # publication publique) : TikTok peut alors bloquer l'écran OAuth avant
    # même que l'utilisateur puisse se connecter.
    scopes = "user.info.basic,video.upload"
    query = {"client_key": cfg["client_key"], "response_type": "code", "scope": scopes,
             "redirect_uri": cfg["redirect_uri"], "state": state, "code_challenge": challenge,
             "code_challenge_method": "S256"}
    return AUTHORIZE + "?" + urlencode(query)


def complete_authorization(account_id: str, code: str, state: str) -> dict:
    cfg = _config(); pending = ROOT / "pending" / f"{_slug(account_id)}.json"
    data = _read_json(pending, {})
    if not data:
        raise ValueError("Connexion expirée : recommence la connexion TikTok.")
    if not secrets.compare_digest(str(data.get("state") or ""), str(state or "")):
        raise ValueError("État OAuth TikTok invalide.")
    response = requests.post(TOKEN_URL, data={"client_key": cfg["client_key"], "client_secret": cfg["client_secret"],
        "code": code, "grant_type": "authorization_code", "redirect_uri": cfg["redirect_uri"],
        "code_verifier": data["verifier"]}, timeout=30)
    payload = response.json() if "json" in response.headers.get("content-type", "") else {}
    if response.status_code >= 300 or not payload.get("access_token"):
        raise ValueError(payload.get("message") or payload.get("error_description") or "Échange OAuth TikTok refusé.")
    now = time.time(); payload["expires_at"] = now + int(payload.get("expires_in") or 0)
    payload["refresh_expires_at"] = now + int(payload.get("refresh_expires_in") or 0); payload["saved_at"] = now
    _save_token(account_id, payload)
    try: pending.unlink()
    except OSError: pass
    return {"ok": True, "account_id": account_id, "scopes": payload.get("scope", "")}


def refresh_access_token(account_id: str) -> dict:
    cfg = _config(); old = _token(account_id)
    if not old.get("refresh_token"):
        raise ValueError("Aucun jeton de renouvellement : reconnecte le compte TikTok.")
    response = requests.post(TOKEN_URL, data={"client_key": cfg["client_key"], "client_secret": cfg["client_secret"],
        "grant_type": "refresh_token", "refresh_token": old["refresh_token"]}, timeout=30)
    payload = response.json() if "json" in response.headers.get("content-type", "") else {}
    if response.status_code >= 300 or not payload.get("access_token"):
        raise ValueError(payload.get("message") or payload.get("error_description") or "Renouvellement TikTok refusé.")
    now = time.time(); merged = {**old, **payload, "expires_at": now + int(payload.get("expires_in") or 0), "saved_at": now}
    if payload.get("refresh_expires_in"):
        merged["refresh_expires_at"] = now + int(payload["refresh_expires_in"])
    _save_token(account_id, merged)
    return merged


def access_token(account_id: str) -> str:
    token = _token(account_id)
    if not token:
        raise ValueError("Compte TikTok non connecté.")
    if float(token.get("expires_at") or 0) <= time.time() + TOKEN_SAFETY_SECONDS:
        token = refresh_access_token(account_id)
    value = str(token.get("access_token") or "")
    if not value:
        raise ValueError("Jeton TikTok indisponible.")
    return value


def _api(method: str, endpoint: str, account_id: str, *, payload: dict | None = None, params: dict | None = None) -> dict:
    response = requests.request(method, API + endpoint, headers={"Authorization": f"Bearer {access_token(account_id)}", "Content-Type": "application/json; charset=UTF-8"}, json=payload, params=params, timeout=45)
    try: body = response.json()
    except ValueError: body = {}
    error = body.get("error") or {}
    if response.status_code >= 300 or (error and error.get("code") not in (None, "ok")):
        raise ValueError(error.get("message") or body.get("message") or f"TikTok API HTTP {response.status_code}")
    return body.get("data") or body


def overview(account_id: str) -> dict:
    # Le Sandbox de cette application dispose de user.info.basic uniquement.
    # Les compteurs et creator_info demandent des scopes supplémentaires et ne
    # doivent pas invalider une connexion OAuth qui est pourtant réussie.
    profile = _api("GET", "/v2/user/info/", account_id,
                   params={"fields": "open_id,avatar_url,display_name"})
    return {"profile": profile.get("user", profile), "creator": {"mode": "basic"}}


def list_videos(account_id: str, cursor: int = 0, max_count: int = 20) -> dict:
    payload = {"cursor": max(0, int(cursor)), "max_count": max(1, min(int(max_count), 20))}
    return _api("POST", "/v2/video/list/", account_id, payload=payload, params={"fields": "id,title,video_description,duration,cover_image_url,share_url,create_time,view_count,like_count,comment_count,share_count"})


def publish_video(account_id: str, video_path: str | Path, title: str, privacy_level: str = "SELF_ONLY", *, disable_comment: bool = False, disable_duet: bool = False, disable_stitch: bool = False) -> dict:
    path = Path(video_path).resolve()
    if not path.is_file() or path.suffix.lower() != ".mp4":
        raise ValueError("Sélectionne un fichier MP4 existant.")
    size = path.stat().st_size
    if size <= 0: raise ValueError("Le fichier vidéo est vide.")
    # TikTok compare strictement video_size, chunk_size et total_chunk_count.
    # La tranche déclarée doit rester dans sa plage 5–64 Mio ; le dernier
    # morceau peut être plus petit. Ceci couvre aussi les petits Shorts.
    chunk_size = max(MIN_UPLOAD_CHUNK_SIZE, min(UPLOAD_CHUNK_SIZE, size))
    chunks = max(1, math.ceil(size / chunk_size))
    granted = {item.strip() for item in str(_token(account_id).get("scope") or "").split(",") if item.strip()}
    source_info = {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk_size, "total_chunk_count": chunks}
    if "video.publish" in granted:
        creator = _api("POST", "/v2/post/publish/creator_info/query/", account_id, payload={})
        options = set(creator.get("privacy_level_options") or [])
        if privacy_level not in options:
            privacy_level = "SELF_ONLY" if "SELF_ONLY" in options else next(iter(options), "SELF_ONLY")
        init = _api("POST", "/v2/post/publish/video/init/", account_id, payload={"post_info": {
            "title": str(title or path.stem).strip()[:220], "privacy_level": privacy_level,
            "disable_duet": bool(disable_duet), "disable_comment": bool(disable_comment), "disable_stitch": bool(disable_stitch),
        }, "source_info": source_info})
        mode = "direct_post"
        message = "Vidéo envoyée à TikTok ; traitement asynchrone en cours."
    elif "video.upload" in granted:
        # Scope Sandbox : TikTok reçoit un brouillon, que l'utilisateur peut
        # terminer dans son application TikTok. Aucune publication publique.
        init = _api("POST", "/v2/post/publish/inbox/video/init/", account_id, payload={"source_info": source_info})
        mode = "inbox_draft"
        privacy_level = "SELF_ONLY"
        message = "Vidéo envoyée comme brouillon TikTok ; termine la publication dans TikTok."
    else:
        raise ValueError("Le compte TikTok n'autorise ni video.upload ni video.publish.")
    upload_url, publish_id = init.get("upload_url"), init.get("publish_id")
    if not upload_url or not publish_id: raise ValueError("TikTok n’a pas fourni d’URL d’envoi.")
    with path.open("rb") as handle:
        start = 0
        while start < size:
            block = handle.read(chunk_size); end = start + len(block) - 1
            response = requests.put(upload_url, data=block, headers={
                "Content-Type": "video/mp4",
                "Content-Length": str(len(block)),
                "Content-Range": f"bytes {start}-{end}/{size}",
            }, timeout=180)
            if response.status_code >= 300: raise ValueError(f"Envoi TikTok interrompu (HTTP {response.status_code}).")
            start = end + 1
    history = _read_json(publications_path(account_id), {"publications": []})
    history.setdefault("publications", []).append({"publish_id": publish_id, "video": str(path), "title": str(title), "privacy_level": privacy_level, "mode": mode, "created_at": time.time()})
    history["publications"] = history["publications"][-200:]; publications_path(account_id).parent.mkdir(parents=True, exist_ok=True); atomic_write_json(publications_path(account_id), history)
    return {"publish_id": publish_id, "privacy_level": privacy_level, "mode": mode, "message": message}


def publication_status(account_id: str, publish_id: str) -> dict:
    return _api("POST", "/v2/post/publish/status/fetch/", account_id, payload={"publish_id": str(publish_id)})


def disconnect(account_id: str) -> None:
    cfg = _config(); token = _token(account_id)
    if token.get("access_token") and cfg["client_key"] and cfg["client_secret"]:
        try: requests.post(API + "/v2/oauth/revoke/", data={"client_key": cfg["client_key"], "client_secret": cfg["client_secret"], "token": token["access_token"]}, timeout=20)
        except requests.RequestException: pass
    try: token_path(account_id).unlink()
    except OSError: pass
