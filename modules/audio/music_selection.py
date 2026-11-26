"""Sélection locale, vérifiée et non répétitive de musique de fond."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path

from core import paths


_PERCUSSION_WORDS = {
    "batterie", "batteries", "drum", "drums", "percussion", "percussions",
    "cymbale", "cymbales", "tambour", "tambours", "clap", "claps",
}


def _est_marquee_percussive(path: Path) -> bool:
    """Écarte les pistes dont le nom identifie explicitement des percussions."""
    def words(value: str) -> set[str]:
        normalized = "".join(char for char in unicodedata.normalize("NFKD", value.lower())
                             if not unicodedata.combining(char))
        return set(re.findall(r"[a-z0-9]+", normalized))

    if words(path.stem) & _PERCUSSION_WORDS:
        return True
    # Les morceaux ComposIA portent des métadonnées, même si leur copie projet
    # a un nom générique comme musique_fond.mp3.
    try:
        index = paths.chemin_data("music_library") / "music_index.json"
        entries = json.loads(index.read_text(encoding="utf-8"))
        resolved = str(path.resolve()).casefold()
        item = next((entry for entry in entries
                     if str(Path(entry.get("path", "")).resolve()).casefold() == resolved), None)
        if item:
            instruments = item.get("instruments") or []
            if words(" ".join(map(str, instruments))) & _PERCUSSION_WORDS:
                return True
            tags = set(map(str, item.get("keywords") or []))
            prompt = str(item.get("prompt") or "").lower()
            explicitly_negative = any(phrase in prompt for phrase in (
                "sans batterie", "sans percussion", "sans percussions", "no drums", "without drums"
            ))
            if not explicitly_negative and tags & _PERCUSSION_WORDS:
                return True
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    return False


def musique_sans_percussion(path: str | Path) -> bool:
    """Retourne False quand le fichier ou ses métadonnées signalent des percussions."""
    return not _est_marquee_percussive(Path(path))


def _duration_seconds(path: Path) -> float:
    """Retourne une durée réelle avec ffprobe, ou 0 si le média est invalide."""
    try:
        result = subprocess.run(
            [str(paths.FFPROBE), "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nokey=1:noprint_wrappers=1", str(path)],
            capture_output=True, text=True, timeout=15, check=False,
        )
        return float(result.stdout.strip()) if result.returncode == 0 else 0.0
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0.0


def musique_valide(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in {".mp3", ".wav"} and path.stat().st_size > 1024 and _duration_seconds(path) > 0


def _history_path() -> Path:
    return paths.DATA_DIR / "music_selection_history.json"


def _read_history() -> list[str]:
    try:
        history = json.loads(_history_path().read_text(encoding="utf-8"))
        return history if isinstance(history, list) else []
    except (OSError, ValueError, json.JSONDecodeError):
        return []


def _write_history(history: list[str]) -> None:
    target = _history_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(history[-20:], ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(target)


def choisir_musique_locale(projet_path: str | Path, music_dir: str | Path | None = None) -> Path | None:
    """Choisit une musique valide en évitant les cinq dernières utilisations.

    Avec une seule musique dans la bibliothèque, elle reste utilisable : le
    résultat le signale implicitement plutôt que de déclarer une fausse variété.
    """
    dossier = Path(music_dir or paths.MUSIC_DIR)
    candidates = sorted(
        (p for p in dossier.glob("*") if musique_valide(p) and not _est_marquee_percussive(p)),
        key=lambda p: p.name.casefold(),
    ) if dossier.exists() else []
    if not candidates:
        return None
    history = _read_history()
    recent = set(history[-5:])
    available = [p for p in candidates if str(p.resolve()) not in recent] or candidates
    project_key = str(Path(projet_path).resolve()).encode("utf-8")
    selected = available[int(hashlib.sha256(project_key).hexdigest(), 16) % len(available)]
    _write_history(history + [str(selected.resolve())])
    return selected


def copier_musique_locale(projet_path: str | Path, music_dir: str | Path | None = None) -> Path | None:
    """Copie la musique choisie dans le projet après validation, sans fichier partiel."""
    selected = choisir_musique_locale(projet_path, music_dir)
    if not selected:
        return None
    audio_dir = Path(projet_path) / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    destination = audio_dir / f"musique_fond{selected.suffix.lower()}"
    # Conserver l'extension audio pour que FFprobe puisse valider le temporaire.
    temporary = destination.with_name(destination.stem + ".tmp" + destination.suffix)
    shutil.copy2(selected, temporary)
    if not musique_valide(temporary):
        temporary.unlink(missing_ok=True)
        return None
    temporary.replace(destination)
    return destination
