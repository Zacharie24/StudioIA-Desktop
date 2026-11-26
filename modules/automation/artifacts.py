"""Validation des artefacts avant qu'une étape StudioIA soit déclarée terminée."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Validation:
    valid: bool
    reason: str = ""


def text_file(path: str | Path, minimum_characters: int = 20) -> Validation:
    path = Path(path)
    if not path.is_file():
        return Validation(False, "fichier absent")
    try:
        content = path.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError) as exc:
        return Validation(False, f"fichier illisible : {exc}")
    if len(content) < minimum_characters:
        return Validation(False, f"contenu trop court ({len(content)} caractères)")
    return Validation(True)


def chapter_set(project_dir: str | Path, expected_count: int) -> Validation:
    directory = Path(project_dir) / "chapters"
    if expected_count < 1:
        return Validation(False, "nombre de chapitres invalide")
    for number in range(1, expected_count + 1):
        result = text_file(directory / f"ch{number:02d}.txt")
        if not result.valid:
            return Validation(False, f"ch{number:02d}.txt : {result.reason}")
    return Validation(True)


def project_json(path: str | Path) -> Validation:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return Validation(False, f"JSON illisible : {exc}")
    if not isinstance(data, dict):
        return Validation(False, "racine JSON non objet")
    return Validation(True)


def media_file(path: str | Path, ffprobe: str = "ffprobe", timeout: int = 20) -> Validation:
    """Vérifie qu'un audio/vidéo existe, est lisible et a une durée strictement positive."""
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        return Validation(False, "fichier absent ou vide")
    command = [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return Validation(False, f"ffprobe indisponible : {exc}")
    if result.returncode != 0:
        return Validation(False, result.stderr.strip() or "ffprobe a échoué")
    try:
        if float(result.stdout.strip()) <= 0:
            return Validation(False, "durée nulle")
    except ValueError:
        return Validation(False, "durée illisible")
    return Validation(True)


def srt_file(path: str | Path) -> Validation:
    result = text_file(path, minimum_characters=10)
    if not result.valid:
        return result
    blocks = Path(path).read_text(encoding="utf-8-sig").strip().split("\n\n")
    previous_end = 0.0
    for index, block in enumerate(blocks, 1):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 3 or " --> " not in lines[1]:
            return Validation(False, f"bloc SRT invalide #{index}")
        start, end = lines[1].split(" --> ", 1)
        try:
            start_seconds, end_seconds = _timestamp(start), _timestamp(end)
        except ValueError:
            return Validation(False, f"timestamp invalide #{index}")
        if end_seconds <= start_seconds or start_seconds < previous_end:
            return Validation(False, f"ordre/chevauchement invalide #{index}")
        previous_end = end_seconds
    return Validation(True)


def image_file(path: str | Path) -> Validation:
    """Vérifie qu'une image est réellement décodable, pas seulement présente."""
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        return Validation(False, "image absente ou vide")
    try:
        from PIL import Image
        with Image.open(path) as image:
            image.verify()
    except (OSError, ValueError, ImportError) as exc:
        return Validation(False, f"image illisible : {exc}")
    return Validation(True)


def image_set(project_dir: str | Path, backgrounds: list[dict]) -> Validation:
    if not backgrounds:
        return Validation(False, "aucun fond déclaré")
    project_dir = Path(project_dir)
    for index, item in enumerate(backgrounds, 1):
        relative_path = item.get("fichier", "") if isinstance(item, dict) else ""
        result = image_file(project_dir / relative_path)
        if not result.valid:
            return Validation(False, f"fond #{index} ({relative_path}) : {result.reason}")
    return Validation(True)


def _timestamp(value: str) -> float:
    hours, minutes, seconds = value.strip().replace(",", ".").split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
