# -*- coding: utf-8 -*-
"""Contrôle déterministe des artefacts avant reprise d'un projet.

Un état sauvegardé est une indication, jamais une preuve : les fichiers sont
donc contrôlés avant toute reprise. Les artefacts invalides restent sur disque
pour diagnostic mais ne sont pas réutilisés par les étapes de génération.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any


def chapter_text_valid(path: str | Path, minimum_characters: int = 40) -> bool:
    """Un chapitre doit être UTF-8, non vide et contenir du texte prononçable."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        return False
    return len(text) >= minimum_characters and any(char.isalpha() for char in text)


def chapter_language_valid(path: str | Path, language: str) -> bool:
    """Rejette les mélanges anglais évidents avant toute réutilisation TTS."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return False
    if language == "fr":
        # "protection" est un mot français parfaitement normal ; l'ancien
        # contrôle le confondait avec l'anglais et pouvait déclencher la
        # régénération complète d'un script français valide.
        english = __import__("re").findall(r"(?i)\b(the|and|with|your|you|lord|god|healing)\b", text)
        return len(english) < 3
    return True


def audio_valid(path: str | Path) -> bool:
    """Vérifie réellement un audio avec FFprobe (durée et piste audio)."""
    try:
        from modules.video.media_validator import MediaValidator, ValidationStatus
        result = MediaValidator().validate(str(path), require_audio=True, require_video=False)
        return result.status in (ValidationStatus.VALID, ValidationStatus.WARNING) and bool(result.has_audio) and bool(result.duration and result.duration > 0)
    except Exception:
        return False


def video_valid(path: str | Path) -> bool:
    try:
        from modules.video.media_validator import MediaValidator, ValidationStatus
        result = MediaValidator().validate(str(path), require_audio=True, require_video=True)
        return (result.status in (ValidationStatus.VALID, ValidationStatus.WARNING)
                and result.has_audio and result.has_video
                and bool(result.duration and result.duration > 0))
    except Exception:
        return False


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def audit_project(project_dir: str | Path, persist: bool = True, on_progress=None) -> dict[str, Any]:
    """Retourne la vérité des fichiers et la première étape qui doit reprendre.

    L'ordre est strict : script -> audio -> médias -> vidéo. Une étape aval ne
    peut jamais être conservée si une dépendance amont est invalide.
    """
    root = Path(project_dir)
    project_path = root / "project.json"
    data = _read_json(project_path)
    if not data:
        return {"ok": False, "erreur": "project.json absent ou illisible", "restart_stage": "script"}

    chapters = data.get("chapitres") if isinstance(data.get("chapitres"), list) else []
    # Une coupure peut arriver après l'écriture de ch01..chNN mais avant la
    # mise à jour de project.json. Le plan est alors la meilleure source pour
    # reconstruire la liste attendue et préserver les chapitres déjà valides.
    if not chapters:
        plan = _read_json(root / "plan.json")
        plan_chapters = plan.get("chapitres") if isinstance(plan.get("chapitres"), list) else []
        chapters = [
            {"id": f"ch{index:02d}", "script_file": f"chapters/ch{index:02d}.txt",
             "audio_file": f"audio/ch{index:02d}.wav"}
            for index, _ in enumerate(plan_chapters, 1)
        ]
    valid_chapters, invalid_chapters = [], []
    if on_progress:
        on_progress({"stage": "script", "current": "plan.json / liste des chapitres", "index": 0, "total": len(chapters)})
    for index, chapter in enumerate(chapters, 1):
        if not isinstance(chapter, dict) or not chapter.get("id"):
            invalid_chapters.append("inconnu")
            continue
        chapter_id = str(chapter["id"])
        if on_progress:
            on_progress({"stage": "script", "current": chapter_id, "index": index, "total": len(chapters)})
        relative = chapter.get("script_file") or f"chapters/{chapter_id}.txt"
        if chapter_text_valid(root / relative) and chapter_language_valid(root / relative, str(data.get("langue") or "fr")):
            valid_chapters.append(chapter_id)
        else:
            invalid_chapters.append(chapter_id)

    # Sans chapitres déclarés, on ne suppose pas qu'un dossier partiel est bon.
    script_complete = bool(chapters) and not invalid_chapters
    valid_audio, invalid_audio = [], []
    if script_complete:
        for index, chapter in enumerate(chapters, 1):
            chapter_id = str(chapter["id"])
            if on_progress:
                on_progress({"stage": "audio", "current": chapter_id, "index": index, "total": len(chapters)})
            relative = chapter.get("audio_file") or f"audio/{chapter_id}.wav"
            if audio_valid(root / relative):
                valid_audio.append(chapter_id)
            else:
                invalid_audio.append(chapter_id)

    final_candidates: list[Path] = []
    if on_progress:
        on_progress({"stage": "video", "current": "vidéo finale", "index": 0, "total": 1})
    final_name = data.get("fichier_final")
    if final_name:
        final_candidates.append(root / final_name)
    final_candidates.extend(sorted((root / "export").rglob("*.mp4")) if (root / "export").exists() else [])
    final_file = next((candidate for candidate in final_candidates if video_valid(candidate)), None)
    # Une musique de fond produite pour le projet doit réellement être mixée
    # avant de déclarer la vidéo finale réutilisable. Une simple piste audio
    # (la voix seule) ne permet pas de prouver ce mixage.
    music_expected = any((root / "audio").glob("musique_fond*.mp3"))
    if music_expected and data.get("mixage_musique") is not True:
        final_file = None

    if not script_complete:
        restart_stage = "script"
    elif invalid_audio:
        restart_stage = "audio"
    elif final_file is None:
        restart_stage = "video"
    else:
        restart_stage = "completed"

    report = {
        "ok": True,
        "project_id": data.get("id", root.name),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "restart_stage": restart_stage,
        "script": {"complete": script_complete, "valid": valid_chapters, "invalid": invalid_chapters},
        "audio": {"complete": script_complete and not invalid_audio, "valid": valid_audio, "invalid": invalid_audio},
        "video": {"complete": final_file is not None, "file": str(final_file) if final_file else ""},
    }

    if persist:
        # Synchronise le projet sur les preuves disque. Les anciens artefacts ne
        # sont pas effacés : la génération les remplacera atomiquement au besoin.
        stages = data.setdefault("etapes", {})
        stages["script"] = "termine" if script_complete else "a_regenerer"
        stages["chapitres"] = "termine" if script_complete else "a_regenerer"
        stages["audio"] = "termine" if script_complete and not invalid_audio else ("a_regenerer" if script_complete else "en_attente")
        stages["video"] = "termine" if final_file else "a_regenerer"
        data.setdefault("resume_validation", report)
        data["resume_validation"] = report
        _atomic_json(project_path, data)
        _atomic_json(root / ".resume_validation.json", report)
    return report
