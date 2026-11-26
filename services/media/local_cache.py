"""Cache local persistant des médias téléchargés, réutilisable hors ligne."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from services.media.licensing import allowed_for_production

ROOT = Path(__file__).resolve().parents[2]
CACHE_ROOT = ROOT / "assets" / "cache"
MANIFEST = CACHE_ROOT / "manifest.json"


def _atomic_write_json(path: Path, data: dict) -> None:
    """Le cache doit rester utilisable sans importer le pipeline de jobs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def _load() -> dict:
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "items": {}}


def get(url: str, destination: str | Path, validator) -> bool:
    """Copie depuis le cache si l'artefact local indexé est encore valide."""
    item = _load().get("items", {}).get(_key(url))
    if not item:
        return False
    if not allowed_for_production(item.get("provenance"))[0]:
        return False
    source = CACHE_ROOT / item.get("path", "")
    if not validator(source).valid:
        return False
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return validator(destination).valid


def get_by_query(kind: str, query: str, destination: str | Path, validator) -> bool:
    """Réutilise un média sans accès réseau à partir de son mot-clé source."""
    normalized = (query or "").strip().lower()
    for item in _load().get("items", {}).values():
        if item.get("kind") != kind or item.get("query") != normalized:
            continue
        if not allowed_for_production(item.get("provenance"))[0]:
            continue
        source = CACHE_ROOT / item.get("path", "")
        if validator(source).valid:
            destination = Path(destination)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            return validator(destination).valid
    return False


def provenance_by_query(kind: str, query: str) -> dict | None:
    """Retourne la provenance approuvée d'un média cache, sans copier le fichier."""
    normalized = (query or "").strip().lower()
    for item in _load().get("items", {}).values():
        if item.get("kind") != kind or item.get("query") != normalized:
            continue
        provenance = item.get("provenance") or {}
        if allowed_for_production(provenance)[0]:
            return dict(provenance)
    return None


def put(url: str, source: str | Path, kind: str, validator, query: str = "",
        metadata: dict | None = None) -> Path | None:
    """Archive une copie validée et met à jour l'index atomiquement."""
    source = Path(source)
    if not validator(source).valid:
        return None
    suffix = source.suffix.lower() or ".bin"
    relative = Path(kind) / f"{_key(url)}{suffix}"
    target = CACHE_ROOT / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if not validator(target).valid:
        temporary = target.with_name(target.name + ".part")
        shutil.copy2(source, temporary)
        temporary.replace(target)
    manifest = _load()
    item = {
        "path": relative.as_posix(), "kind": kind,
        "source_url": url, "cached_at": datetime.now(timezone.utc).isoformat(),
        "size": target.stat().st_size, "query": (query or "").strip().lower(),
    }
    if metadata:
        item["provenance"] = dict(metadata)
    manifest.setdefault("items", {})[_key(url)] = item
    _atomic_write_json(MANIFEST, manifest)
    return target
