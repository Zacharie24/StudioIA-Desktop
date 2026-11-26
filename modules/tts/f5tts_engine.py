# -*- coding: utf-8 -*-
"""
f5tts_engine.py — Intégration F5-TTS comme moteur TTS supplémentaire.

F5-TTS est intégré AU TTS Manager existant (run_tts.py / generate_shorts.py),
pas comme une application séparée ni un pipeline parallèle.

Responsabilités :
- Détecter la disponibilité du pack F5-TTS (venv + module f5tts_generator).
- Charger un modèle compatible créole haïtien (vérifié avant téléchargement).
- Générer de l'audio à partir d'un texte + voix (zero-shot via référence audio).
- Fallback contrôlé : retry → voix F5 de repli → erreur contrôlée (jamais
  l'échec de toute la vidéo pour un seul segment F5 qui échoue).
- Réutiliser le modèle chargé (max_concurrent_jobs = 1 par défaut).

Le système détecte automatiquement le provider depuis la voix choisie
(voir voix_config.py : moteur="f5tts").

NOTE : F5-TTS n'est PAS installé par défaut. Ce module dégrade gracieusement
(retourne False avec message clair) si le pack est absent, pour ne rien casser.
"""

import os
import sys
import json
import shutil
import subprocess
import time
from pathlib import Path

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent
    while not (_rac / "core" / "paths.py").exists() and _rac.parent != _rac:
        _rac = _rac.parent
    sys.path.insert(0, str(_rac))
    from core import paths

try:
    from .voix_config import F5TTS_VOIX_PROFILS
except (ImportError, ValueError):
    sys.path.insert(0, str(Path(__file__).parent))
    from voix_config import F5TTS_VOIX_PROFILS


def log(msg):
    print(f"[F5-TTS] {msg}")


# ── Détection du pack F5-TTS ──────────────────────────────────────────────────

def f5tts_path():
    """Chemin du pack F5-TTS (venv + module), ou None si absent.

    Ordre de résolution :
      1. config.json -> f5tts_external_path
      2. DATA_DIR/f5tts (pack installé)
      3. dossier C:\\f5tts (compat développement)
    """
    try:
        cfg = paths.lire_config()
    except Exception:
        cfg = {}
    p = cfg.get("f5tts_external_path")
    if p and Path(p).exists():
        return str(p)

    d = paths.chemin_data("f5tts")
    if (d / "venv" / "Scripts" / "python.exe").exists() or (d / "f5tts_generator.py").exists():
        return str(d)

    legacy = Path(r"C:\f5tts")
    if legacy.exists():
        return str(legacy)
    return None


def f5tts_venv_python():
    """Interpréteur Python du venv F5-TTS ou None."""
    t = f5tts_path()
    if not t:
        return None
    vp = Path(t) / "venv" / "Scripts" / "python.exe"
    return str(vp) if vp.exists() else None


def is_f5tts_available():
    """True uniquement si le moteur *et* le modèle créole sont présents."""
    root = f5tts_path()
    return bool(root and f5tts_venv_python() and (Path(root) / "models" /
                "F5-TTS-OpenBible-Haitian-Creole" / "model_last.pt").is_file())


def f5tts_execution_readiness():
    """Vérifie que cette machine peut charger le gros modèle créole sans crash.

    Le checkpoint créole est bien plus lourd que les profils de voix affichés.
    Sur un PC Windows sans CUDA et avec peu de RAM, tenter l'inférence fait
    fermer le processus par manque de mémoire : on le refuse donc explicitement.
    """
    if not is_f5tts_available():
        return False, "Le moteur F5 ou le modèle créole est absent."
    try:
        import ctypes
        class _MemoryStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        mem = _MemoryStatus(); mem.dwLength = ctypes.sizeof(mem)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))
        ram_gb = mem.ullTotalPhys / (1024 ** 3)
    except Exception:
        ram_gb = 0
    # Ce checkpoint de 5 Go exige une marge importante pendant l'inférence CPU.
    # Une machine CUDA est validée à l'intérieur du venv F5; sans cette garantie,
    # 24 Go de RAM est le minimum prudent.
    if ram_gb and ram_gb < 24:
        return False, f"F5 créole exige un GPU CUDA ou au moins 24 Go de RAM; cette machine dispose d'environ {ram_gb:.0f} Go."
    return True, "Machine compatible avec l'exécution F5."


def f5tts_reference_dir():
    """Dossier privé des références F5, indépendant des clones XTTS."""
    try:
        cfg = paths.lire_config()
    except Exception:
        cfg = {}
    return Path(cfg.get("f5tts_ref_audio_dir") or paths.chemin_data("f5tts", "references"))


def lister_references_f5():
    """Etat des emplacements de référence F5 sans exposer les fichiers audio."""
    resultats = []
    ref_dir = f5tts_reference_dir()
    for key, profil in F5TTS_VOIX_PROFILS.items():
        wav = ref_dir / f"{key}.wav"
        meta = ref_dir / f"{key}.json"
        texte = ""
        try:
            texte = json.loads(meta.read_text(encoding="utf-8")).get("reference_text", "")
        except Exception:
            pass
        resultats.append({"key": key, "label": profil.get("id", key),
                          "gender": profil.get("metadata", {}).get("gender", "unknown"),
                          "ready": wav.is_file() and bool(texte.strip()),
                          "reference_text": texte})
    return resultats


def enregistrer_reference_f5(source_path, voice_key, reference_text):
    """Valide et normalise une référence utilisateur pour F5-TTS.

    La transcription est obligatoire : F5 a besoin des mots réellement
    prononcés. L'écriture atomique préserve une référence existante si une
    importation échoue ou est interrompue.
    """
    if voice_key not in F5TTS_VOIX_PROFILS:
        raise ValueError("Emplacement de voix F5 inconnu")
    if not str(reference_text or "").strip():
        raise ValueError("La transcription exacte de la référence est obligatoire")
    source = Path(source_path)
    if not source.is_file():
        raise ValueError("Fichier audio de référence introuvable")
    if not Path(paths.FFMPEG).exists() or not Path(paths.FFPROBE).exists():
        raise RuntimeError("FFmpeg et FFprobe sont requis pour préparer la référence F5")

    ref_dir = f5tts_reference_dir()
    ref_dir.mkdir(parents=True, exist_ok=True)
    cible = ref_dir / f"{voice_key}.wav"
    temporaire = ref_dir / f".{voice_key}.tmp.wav"
    check = subprocess.run([str(paths.FFMPEG), "-y", "-i", str(source), "-vn", "-ac", "1", "-ar", "24000",
                            "-c:a", "pcm_s16le", str(temporaire)], capture_output=True, timeout=90)
    if check.returncode != 0 or not temporaire.is_file() or temporaire.stat().st_size < 4096:
        temporaire.unlink(missing_ok=True)
        raise RuntimeError("La référence audio ne peut pas être lue ou convertie")
    probe = subprocess.run([str(paths.FFPROBE), "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=noprint_wrappers=1:nokey=1", str(temporaire)],
                           capture_output=True, text=True, timeout=30)
    try:
        duree = float(probe.stdout.strip())
    except (TypeError, ValueError):
        duree = 0.0
    if not 4.0 <= duree <= 30.0:
        temporaire.unlink(missing_ok=True)
        raise ValueError("La référence doit durer entre 4 et 30 secondes (idéalement 6 à 12 secondes)")
    os.replace(temporaire, cible)
    meta = ref_dir / f"{voice_key}.json"
    meta_tmp = ref_dir / f".{voice_key}.tmp.json"
    meta_tmp.write_text(json.dumps({"voice_key": voice_key, "reference_text": reference_text.strip(),
                                    "duration_seconds": round(duree, 3), "updated_at": time.time()},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(meta_tmp, meta)
    return {"ok": True, "voice_key": voice_key, "duration_seconds": round(duree, 2)}


# ── Référence audio / texte pour zero-shot ────────────────────────────────────

def _resoudre_reference(voice_key):
    """Retourne (reference_audio, reference_text) pour une voix F5."""
    profil = F5TTS_VOIX_PROFILS.get(voice_key, {})
    ref_audio = profil.get("reference_audio", "") or ""
    ref_text = profil.get("reference_text", "") or ""

    # Si aucune référence définie, chercher dans le dossier de références F5
    if not ref_audio:
        cfg = {}
        try:
            cfg = paths.lire_config()
        except Exception:
            pass
        ref_dir = f5tts_reference_dir()
        cand = Path(ref_dir) / f"{voice_key}.wav"
        if cand.exists():
            ref_audio = str(cand)
            try:
                ref_text = json.loads((Path(ref_dir) / f"{voice_key}.json").read_text(encoding="utf-8")).get(
                    "reference_text", "")
            except Exception:
                ref_text = ""

    return ref_audio, ref_text


# ── Génération ────────────────────────────────────────────────────────────────

def generer_audio_f5tts(texte, output_wav, voice_key="haitian_female_01",
                        moteur="f5tts", retry_count=2):
    """Génère un fichier audio via F5-TTS.

    Args:
        texte: texte en créole haïtien (ou autre) à synthétiser.
        output_wav: chemin du fichier .wav de sortie.
        voice_key: clé de voix F5 (ex: haitian_female_01).
        moteur: toujours "f5tts" (cohérence avec voix_config).
        retry_count: tentatives contrôlées avant échec.

    Returns:
        str: chemin du wav généré si succès, sinon None.
    """
    venv_python = f5tts_venv_python()
    if not venv_python:
        log("Pack F5-TTS absent — impossible de générer (fallback géré par l'appelant)")
        return None

    execution_ok, execution_message = f5tts_execution_readiness()
    if not execution_ok:
        log(execution_message)
        return None

    f5_root = f5tts_path()
    ref_audio, ref_text = _resoudre_reference(voice_key)

    if not ref_audio or not Path(ref_audio).exists():
        log(f"Référence audio manquante pour '{voice_key}' — F5-TTS zero-shot impossible")
        return None
    if not ref_text:
        log(f"Texte de référence manquant pour '{voice_key}'")
        return None

    # Script d'appel dans le venv F5 (réutilise le module f5tts_generator du pack)
    script = f"""
import sys, os, json
sys.path.insert(0, r"{f5_root}")
try:
    from f5tts_generator import generer_voix_f5
    resultat = generer_voix_f5(
        texte={repr(texte)},
        reference_audio={repr(ref_audio)},
        reference_text={repr(ref_text)},
        voice_key={repr(voice_key)},
        output_path={repr(str(output_wav))}
    )
    if resultat and os.path.exists(resultat):
        print("OK:" + resultat)
    else:
        print("ECHEC")
except Exception as e:
    import traceback
    traceback.print_exc()
    print("ECHEC:" + str(e))
"""
    script_path = Path(output_wav).with_suffix(".f5_gen.py")
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(script, encoding="utf-8")

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"

    for tentative in range(max(1, retry_count + 1)):
        try:
            log(f"Génération F5-TTS (tentative {tentative+1}/{retry_count+1}) voix={voice_key}")
            result = subprocess.run(
                [venv_python, str(script_path)],
                capture_output=True,
                cwd=f5_root,
                env=env,
                timeout=900
            )
            stdout = (result.stdout or b"").decode("utf-8", errors="replace")
            stderr = (result.stderr or b"").decode("utf-8", errors="replace")
            for ligne in stdout.splitlines():
                if ligne.startswith("OK:"):
                    chemin = ligne[3:].strip()
                    if chemin and Path(chemin).exists():
                        log(f"Audio F5 généré: {chemin}")
                        return chemin
            if result.returncode != 0:
                detail = (stderr or stdout).strip().splitlines()[-12:]
                log("  échec du moteur F5 : " + " | ".join(detail))
                # Le sous-processus F5 tourne dans son propre venv : conserver
                # sa sortie près de l'essai rend les erreurs récupérables et
                # évite qu'un échec CPU/torch soit silencieusement perdu.
                try:
                    script_path.with_suffix(".f5.log").write_text(
                        "STDOUT\n" + stdout + "\n\nSTDERR\n" + stderr,
                        encoding="utf-8",
                    )
                except OSError:
                    pass
            if tentative < retry_count:
                log(f"  tentative {tentative+1} échouée, retry...")
                time.sleep(1.0)
        except subprocess.TimeoutExpired:
            log(f"  timeout F5-TTS (tentative {tentative+1})")
        except Exception as e:
            log(f"  erreur F5-TTS: {e}")

    return None


# ── Echec contrôlé F5 ─────────────────────────────────────────────────────────

def generer_audio_f5tts_avec_fallback(texte, output_wav, voice_key="haitian_female_01",
                                       langue="ht", retry_count=2):
    """Génère via F5, sans substituer silencieusement une autre langue."""
    wav = generer_audio_f5tts(texte, output_wav, voice_key=voice_key, retry_count=retry_count)
    if wav:
        return wav
    log(f"F5-TTS échoué pour '{voice_key}' — aucun remplacement de langue n'est autorisé")
    return None
