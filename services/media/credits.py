"""Crédits de médias traçables, exportables et compatibles YouTube."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from modules.automation.job_state import atomic_write_json


def _credits_from_data(data: dict[str, Any]) -> list[dict[str, Any]]:
    candidates = list(data.get("media_credits") or [])
    for background in ((data.get("images_data") or {}).get("backgrounds") or []):
        provenance = background.get("provenance") if isinstance(background, dict) else None
        if provenance:
            candidates.append(provenance)
    unique: list[dict[str, Any]] = []
    seen = set()
    for item in candidates:
        if not isinstance(item, dict) or not item.get("credit"):
            continue
        key = (item.get("provider"), item.get("source_page") or item.get("source_url"), item.get("credit"))
        if key not in seen:
            seen.add(key)
            unique.append(dict(item))
    return unique


def project_credits(project_path: str | Path) -> list[dict[str, Any]]:
    project = Path(project_path)
    try:
        data = json.loads((project / "project.json").read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return []
    return _credits_from_data(data)


def credit_lines(credits: list[dict[str, Any]]) -> list[str]:
    lines = []
    for credit in credits:
        text = " ".join(str(credit.get("credit") or "").split())
        link = str(credit.get("source_page") or credit.get("source_url") or "").strip()
        if text:
            lines.append(f"- {text}{' : ' + link if link else ''}")
    return lines


def write_project_credits(project_path: str | Path) -> Path | None:
    """Écrit un sidecar de crédits sans modifier le rendu de la vidéo."""
    project = Path(project_path)
    credits = project_credits(project)
    if not credits:
        return None
    export = project / "export"
    export.mkdir(parents=True, exist_ok=True)
    atomic_write_json(export / "media_credits.json", {"version": 1, "credits": credits})
    text_path = export / "media_credits.txt"
    temporary = text_path.with_name(text_path.name + ".tmp")
    temporary.write_text("Sources et crédits visuels\n\n" + "\n".join(credit_lines(credits)) + "\n", encoding="utf-8")
    temporary.replace(text_path)
    return text_path


def append_credits_to_description(description: str, project_path: str | Path, limit: int = 4900) -> str:
    """Ajoute les crédits exacts à la description YouTube, sans doublons."""
    credits = project_credits(project_path)
    lines = credit_lines(credits)
    if not lines:
        return str(description or "").strip()
    section = "Sources et crédits visuels :\n" + "\n".join(lines)
    base = str(description or "").strip()
    if "Sources et crédits visuels :" in base:
        return base[:limit]
    combined = (base + "\n\n" if base else "") + section
    return combined[:limit].rstrip()
