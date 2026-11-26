"""Connecteur StudioIA -> ComposIA Next avec bibliothèque sémantique de secours."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

from core import paths


STOPWORDS = {
    "avec", "pour", "dans", "sans", "une", "des", "musique", "instrumentale",
    "fond", "video", "sujet", "originale", "volume", "adaptee", "fais", "moi",
    "batterie", "batteries", "percussion", "percussions", "cymbales", "tambour",
}
PERCUSSION_WORDS = {
    "batterie", "batteries", "drum", "drums", "percussion", "percussions",
    "cymbale", "cymbales", "tambour", "tambours", "clap", "claps",
}
STYLE_WORDS = {
    "priere": {"priere", "dieu", "seigneur", "spirituel", "biblique", "amen"},
    "gospel": {"gospel", "louange", "eglise", "choeur", "joyeux"},
    "cinematique": {"cinematique", "histoire", "narration", "epique", "dramatique"},
    "meditation": {"meditation", "calme", "zen", "relaxation", "paisible"},
    "melancolique": {"melancolique", "triste", "nostalgique", "solitude"},
    "ballade": {"ballade", "romantique", "douce", "piano"},
}


def _normaliser(text):
    value = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in value if not unicodedata.combining(c)).lower()


def mots_cles(prompt):
    words = re.findall(r"[a-z0-9]+", _normaliser(prompt))
    return list(dict.fromkeys(w for w in words if len(w) >= 4 and w not in STOPWORDS))[:12]


def detecter_style(prompt):
    tokens = set(mots_cles(prompt))
    scores = {style: len(tokens & words) for style, words in STYLE_WORDS.items()}
    style, score = max(scores.items(), key=lambda item: (item[1], item[0]))
    return style if score else "priere"


def _config():
    try:
        return paths.lire_config()
    except Exception:
        return {}


def composia_root():
    cfg = _config()
    explicit = os.environ.get("COMPOSIA_NEXT_DIR") or cfg.get("composia_next_path")
    return Path(explicit) if explicit else Path.home() / "Desktop" / "ComposIA_Next"


def library_dir():
    path = paths.chemin_data("music_library")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _index_path():
    return library_dir() / "music_index.json"


def _atomic_json(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _lire_index():
    try:
        data = json.loads(_index_path().read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _nom_semantique(style, keywords, seed, extension):
    tags = [style] + [k for k in keywords if k != style][:4]
    return "composia_%s_%s%s" % ("_".join(tags), seed, extension.lower())


def _enregistrer_bibliotheque(source, prompt, style, keywords, seed):
    source = Path(source)
    destination = library_dir() / _nom_semantique(style, keywords, seed, source.suffix)
    shutil.copy2(source, destination)
    items = [x for x in _lire_index() if x.get("path") != str(destination)]
    items.append({
        "path": str(destination), "style": style, "keywords": keywords,
        "seed": seed, "prompt": prompt, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    })
    _atomic_json(_index_path(), items[-500:])
    return destination


def selectionner_fallback(prompt):
    wanted = set(mots_cles(prompt))
    style = detecter_style(prompt)
    candidates = []
    for item in _lire_index():
        path = Path(item.get("path", ""))
        if path.is_file():
            stem_words = set(re.findall(r"[a-z0-9]+", _normaliser(path.stem)))
            instrument_words = set(
                re.findall(r"[a-z0-9]+", _normaliser(" ".join(item.get("instruments", []))))
            )
            keyword_words = set(item.get("keywords", []))
            source_prompt = _normaliser(item.get("prompt", ""))
            explicitly_negative = any(
                phrase in source_prompt for phrase in
                ("sans batterie", "sans percussion", "sans percussions", "no drums", "without drums")
            )
            if (stem_words | instrument_words) & PERCUSSION_WORDS:
                continue
            if not explicitly_negative and keyword_words & PERCUSSION_WORDS:
                continue
            score = 8 * (item.get("style") == style) + 2 * len(wanted & set(item.get("keywords", [])))
            candidates.append((score, path.name.lower(), path, item))
    # Compatibilité avec la bibliothèque historique, nom de fichier comme tags.
    for folder in (paths.MUSIC_DIR,):
        if folder.exists():
            for path in list(folder.glob("*.mp3")) + list(folder.glob("*.wav")):
                tags = set(mots_cles(path.stem))
                stem_words = set(re.findall(r"[a-z0-9]+", _normaliser(path.stem)))
                if stem_words & PERCUSSION_WORDS:
                    continue
                score = 2 * len(wanted & tags) + (5 if style in tags else 0)
                candidates.append((score, path.name.lower(), path, {"style": style, "keywords": list(tags)}))
    if not candidates:
        return None
    candidates.sort(key=lambda row: (-row[0], row[1]))
    return candidates[0][2]


def _copier_vers_projet(source, projet_path, nom="musique_fond"):
    audio = Path(projet_path) / "audio"
    audio.mkdir(parents=True, exist_ok=True)
    source = Path(source)
    destination = audio / (nom + source.suffix.lower())
    shutil.copy2(source, destination)
    return destination


def generer_musique_fond_next(projet_path, prompt, nom="musique_fond", model="mistral",
                               duree_cible=None, soundfont_path=None, moteur=None,
                               peripherique="Mixage stereo", harmonie=None):
    """Génère avec Next; en cas d'échec sélectionne la meilleure musique indexée."""
    del model, soundfont_path, peripherique
    root = composia_root()
    keywords = mots_cles(prompt)
    style = detecter_style(prompt)
    seed = int(hashlib.sha256(_normaliser(prompt).encode("utf-8")).hexdigest()[:8], 16)
    project = Path(projet_path)
    generation_dir = project / "audio" / "composia_next" / _nom_semantique(style, keywords, seed, "")
    cfg = _config()
    # Configuration globale ou specifique a l'appel. Le dict est transmis au
    # CLI en JSON afin que StudioIA et ComposIA partagent UN SEUL moteur.
    harmonie = harmonie if isinstance(harmonie, dict) else cfg.get("composia_harmony")
    quality = cfg.get("composia_next_quality", "fast")
    timeout = max(30, int(cfg.get("composia_next_timeout_seconds", 180)))
    python = cfg.get("composia_next_python") or shutil.which("python") or sys.executable
    duration_minutes = max(0.5, min(5.0, float(duree_cible or 60) / 60.0))
    command = [
        str(python), str(root / "generate.py"), prompt,
        "--sans-ia", "--sans-batterie", "--quality", str(quality), "--style", style,
        "--duree", str(duration_minutes), "--seed", str(seed),
        "--moteur", "tinysf" if moteur in (None, "fluidsynth") else str(moteur),
        "--sortie", str(generation_dir), "--silent",
    ]
    if isinstance(harmonie, dict):
        command.extend(["--harmonie-json", json.dumps(harmonie, ensure_ascii=True)])
    error = None
    try:
        if not (root / "generate.py").is_file():
            raise FileNotFoundError("ComposIA Next introuvable: %s" % root)
        completed = subprocess.run(command, cwd=str(root), capture_output=True, text=True,
                                   timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if completed.returncode != 0:
            raise RuntimeError((completed.stderr or completed.stdout or "échec sans message")[-2000:])
        masters = sorted(generation_dir.glob("*master.mp3")) or sorted(generation_dir.glob("*master.wav"))
        if not masters:
            raise RuntimeError("ComposIA Next n'a produit aucun master")
        master = masters[0]
        library = _enregistrer_bibliotheque(master, prompt, style, keywords, seed)
        destination = _copier_vers_projet(master, project, nom)
        harmony_analysis = {}
        reports = sorted(generation_dir.glob("*_rapport.json"))
        if reports:
            try:
                harmony_analysis = json.loads(reports[0].read_text(encoding="utf-8")).get("composition", {}).get("harmony_analysis", {})
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        return {"succes": True, "mp3": str(destination) if destination.suffix == ".mp3" else None,
                "wav": str(destination) if destination.suffix == ".wav" else None,
                "source": "composia_next", "fallback": False, "style": style,
                "keywords": keywords, "seed": seed, "library_path": str(library),
                "generation_dir": str(generation_dir), "harmony_analysis": harmony_analysis}
    except Exception as exc:
        error = str(exc)

    fallback = selectionner_fallback(prompt)
    if fallback:
        destination = _copier_vers_projet(fallback, project, nom)
        return {"succes": True, "mp3": str(destination) if destination.suffix == ".mp3" else None,
                "wav": str(destination) if destination.suffix == ".wav" else None,
                "source": "semantic_library", "fallback": True, "style": style,
                "keywords": keywords, "seed": seed, "generator_error": error}
    return {"succes": False, "error": error or "aucune musique de secours compatible",
            "source": "none", "fallback": True, "style": style, "keywords": keywords}
