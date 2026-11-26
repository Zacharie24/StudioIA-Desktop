"""Bibliothèque locale réutilisable des visuels générés par Studio IA.

Chaque entrée garde son fichier, ses mots-clés et sa provenance. Les projets
peuvent donc être supprimés ou archivés sans perdre le stock de visuels utile
au mode local.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from core import paths


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
STOP_WORDS = {"avec", "dans", "pour", "sans", "une", "des", "les", "the", "and", "with", "from", "that", "this", "video", "short"}


def _root() -> Path:
    root = paths.ASSETS_DIR / "visual_library"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _manifest_path() -> Path:
    return _root() / "manifest.json"


def _read_manifest() -> dict:
    try:
        data = json.loads(_manifest_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"items": []}
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "items": []}


def _write_manifest(data: dict) -> None:
    target = _manifest_path()
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, target)


def keywords_for(text: str, maximum: int = 14) -> list[str]:
    words = re.findall(r"[a-zà-öø-ÿ0-9]{3,}", str(text or "").lower())
    output: list[str] = []
    for word in words:
        if word not in STOP_WORDS and word not in output:
            output.append(word)
        if len(output) >= maximum:
            break
    return output


def register_image(source: str | Path, *, keywords: list[str], provider: str,
                   prompt: str = "", project_id: str = "", scene: int = 0,
                   source_metadata: dict | None = None) -> str:
    """Place un visuel validé dans la bibliothèque avec son index de recherche."""
    source = Path(source)
    if not source.is_file() or source.suffix.lower() not in IMAGE_EXTENSIONS:
        return ""
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:20]
    destination = _root() / f"{digest}{source.suffix.lower()}"
    if not destination.exists():
        try:
            os.link(source, destination)  # aucun espace doublé sur le même disque
        except OSError:
            shutil.copy2(source, destination)
    manifest = _read_manifest()
    items = [item for item in manifest.get("items", []) if item.get("id") != digest]
    item = {
        "id": digest,
        "path": str(destination),
        "keywords": list(dict.fromkeys(str(x).lower() for x in keywords if str(x).strip())),
        "provider": provider,
        "prompt": prompt[:1200],
        "project_id": project_id,
        "scene": int(scene),
    }
    if isinstance(source_metadata, dict):
        item["source_metadata"] = {
            str(key): str(value)[:1000]
            for key, value in source_metadata.items()
            if value is not None and str(value).strip()
        }
    items.append(item)
    manifest["version"] = 1
    manifest["items"] = items[-5000:]
    _write_manifest(manifest)
    return str(destination)


def metadata_for_image(path: str | Path) -> dict:
    """Retourne les métadonnées de licence enregistrées pour un visuel."""
    try:
        resolved = str(Path(path).resolve())
        for item in _read_manifest().get("items", []):
            if str(Path(str(item.get("path") or "")).resolve()) == resolved:
                return dict(item.get("source_metadata") or {})
    except (OSError, TypeError, ValueError):
        pass
    return {}


def find_images(query: str, *, limit: int = 5, exclude: set[str] | None = None) -> list[str]:
    """Recherche locale avec rotation des fichiers déjà utilisés récemment."""
    wanted = set(keywords_for(query))
    excluded = {str(Path(item).resolve()) for item in (exclude or set())}
    candidates = []
    manifest = _read_manifest()
    for item in manifest.get("items", []):
        path = Path(str(item.get("path") or ""))
        if not path.is_file() or str(path.resolve()) in excluded:
            continue
        score = len(wanted.intersection(set(item.get("keywords") or [])))
        if score:
            candidates.append((score, int(item.get("usage_count") or 0),
                               str(item.get("last_used_at") or ""), str(path), item))
    candidates.sort(key=lambda row: (-row[0], row[1], row[2], row[3]))
    chosen = candidates[:max(1, int(limit))]
    if chosen:
        used_at = datetime.now(timezone.utc).isoformat()
        chosen_ids = {str(row[4].get("id")) for row in chosen}
        for item in manifest.get("items", []):
            if str(item.get("id")) in chosen_ids:
                item["usage_count"] = int(item.get("usage_count") or 0) + 1
                item["last_used_at"] = used_at
        _write_manifest(manifest)
    return [row[3] for row in chosen]
