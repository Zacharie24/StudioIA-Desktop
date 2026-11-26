import json, os, re, sys, shutil, subprocess
from pathlib import Path
import wave
from datetime import datetime

# Support relative imports when called as module or direct
try:
    from .voix_config import VOIX_DISPONIBLES, LANGUES_SUPPORTEES
except (ImportError, ValueError):
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from tts.voix_config import VOIX_DISPONIBLES, LANGUES_SUPPORTEES

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent
    while not (_rac / "core" / "paths.py").exists() and _rac.parent != _rac:
        _rac = _rac.parent
    sys.path.insert(0, str(_rac))
    from core import paths

# Import F5-TTS engine (optionnel - ne casse pas si absent)
try:
    from .f5tts_engine import is_f5tts_available, generer_audio_f5tts_avec_fallback
    F5TTS_AVAILABLE = is_f5tts_available()
except (ImportError, Exception):
    F5TTS_AVAILABLE = False
    def is_f5tts_available():
        return False
    def generer_audio_f5tts_avec_fallback(texte, output_wav, voice_key, langue, retry_count):
        return None

# The provider abstraction still contains a placeholder XTTS implementation.
# Use the maintained legacy tts_total path for local XTTS until that provider
# is implemented; leaving this flag undefined made every non-HF TTS fail.
TTS_PROVIDER_AVAILABLE = False

def log(msg, job_id: str = None):
    """Log avec préfixe job_id pour traçabilité structurée."""
    if job_id:
        print(f"[JOB:{job_id}] [TTS] {msg}")
    else:
        print(f"[TTS] {msg}")


def _hf_quota_or_credits_exhausted(message: str) -> bool:
    """Detect provider capacity/billing exhaustion that should use local XTTS."""
    text = str(message or "").casefold()
    markers = (
        "xtts_fallback_required", "zerogpu", "zero gpu", "quota", "rate limit",
        "too many requests", "insufficient credit", "insufficient funds",
        "credits exhausted", "credit balance", "out of credits", "billing limit",
        "payment required", "resource exhausted", "usage limit",
    )
    return any(marker in text for marker in markers) or bool(re.search(r"\b(?:402|429)\b", text))

def lire_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)

def ecrire_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _tts_project_lock(output_wav: str | Path) -> Path | None:
    """Fichier de verrouillage moteur/voix pour garder un timbre cohérent par projet."""
    target = Path(output_wav)
    return target.parent / "tts_provider_lock.json" if target.parent.name.lower() == "audio" else None


def _read_tts_project_lock(output_wav: str | Path) -> dict:
    lock_path = _tts_project_lock(output_wav)
    if not lock_path or not lock_path.is_file():
        return {}
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, json.JSONDecodeError):
        return {}


def _write_tts_project_lock(output_wav: str | Path, **values) -> None:
    lock_path = _tts_project_lock(output_wav)
    if not lock_path:
        return
    try:
        old = _read_tts_project_lock(output_wav)
        temporary = lock_path.with_suffix(".tmp")
        temporary.write_text(json.dumps({**old, **values}, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, lock_path)
    except OSError as exc:
        print(f"[TTS] Verrou de cohérence voix non sauvegardé : {exc}")


def _publish_tts_runtime(output_wav: str | Path, engine: str, voice: str, state: str, message: str) -> None:
    """Publie le moteur réellement actif dans l'état de suivi de l'édition."""
    try:
        from core import paths
        target = Path(output_wav)
        status_path = Path(paths.DATA_DIR) / "hf_tts_status.json"
        project_id = target.parent.parent.name
        try:
            previous = json.loads(status_path.read_text(encoding="utf-8"))
            if not isinstance(previous, dict) or previous.get("project_id") != project_id:
                previous = {}
        except (OSError, ValueError):
            previous = {}
        provider = "xtts_local" if str(engine).lower() == "xtts" else f"{engine}_local"
        payload = {**previous, "project_id": project_id, "updated_at": datetime.now().isoformat(timespec="seconds"),
                   "state": state, "engine": engine, "provider": provider, "voice_key": voice,
                   "message": message}
        temporary = status_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, status_path)
    except Exception:
        pass


def _duree_audio_secondes(audio_path: str) -> float:
    """Retourne une durée réelle, indépendamment du moteur TTS employé."""
    try:
        with wave.open(str(audio_path), "rb") as handle:
            rate = handle.getframerate()
            return handle.getnframes() / rate if rate else 0.0
    except Exception:
        pass
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(audio_path)],
            capture_output=True, text=True, timeout=20,
        )
        return float((result.stdout or "0").strip() or 0)
    except Exception:
        return 0.0


def _timestamp_srt(secondes: float) -> str:
    millisecondes = max(0, int(round(secondes * 1000)))
    heures, reste = divmod(millisecondes, 3_600_000)
    minutes, reste = divmod(reste, 60_000)
    secondes_entieres, ms = divmod(reste, 1000)
    return f"{heures:02d}:{minutes:02d}:{secondes_entieres:02d},{ms:03d}"


def generer_srt_secours(texte: str, audio_path: str, output_srt: str) -> bool:
    """Crée un SRT par durée audio quand le moteur n'en produit pas.

    Les blocs courts ne masquent pas les visuels. Leur timing est réparti sur
    le WAV réellement généré : une prière ne peut plus être rendue sans SRT.
    """
    mots = re.findall(r"[\wÀ-ÖØ-öø-ÿ]+(?:['’\-][\wÀ-ÖØ-öø-ÿ]+)*", texte or "")
    duree = _duree_audio_secondes(audio_path)
    if not mots or duree <= 0:
        return False

    groupes, debut, courant = [], 0, []
    for index, mot in enumerate(mots):
        proposition = " ".join(courant + [mot])
        if courant and (len(proposition) > 42 or len(courant) >= 7):
            groupes.append((debut, index, " ".join(courant)))
            debut, courant = index, [mot]
        else:
            courant.append(mot)
    if courant:
        groupes.append((debut, len(mots), " ".join(courant)))

    lignes = []
    for numero, (premier, dernier, bloc) in enumerate(groupes, 1):
        start = premier * duree / len(mots)
        end = min(duree, max(start + 0.35, dernier * duree / len(mots) - 0.04))
        lignes.extend([str(numero), f"{_timestamp_srt(start)} --> {_timestamp_srt(end)}", bloc, ""])

    cible = Path(output_srt)
    cible.parent.mkdir(parents=True, exist_ok=True)
    temporaire = cible.with_suffix(cible.suffix + ".tmp")
    try:
        temporaire.write_text("\n".join(lignes).strip() + "\n", encoding="utf-8")
        os.replace(temporaire, cible)
        return cible.stat().st_size > 0
    except OSError:
        try:
            temporaire.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def assurer_srt_chapitre(ch_file: str, audio_path: str, output_srt: str, job_id: str = None) -> bool:
    """Conserve un SRT fourni par le TTS ou produit un SRT de secours."""
    cible = Path(output_srt)
    if cible.is_file() and cible.stat().st_size > 20:
        return True
    try:
        texte = Path(ch_file).read_text(encoding="utf-8-sig")
    except OSError:
        return False
    ok = generer_srt_secours(texte, audio_path, output_srt)
    log(f"{cible.stem} SRT {'de secours généré' if ok else 'de secours impossible'}", job_id)
    return ok


def choisir_voix(voix_defaut="2"):
    import sys
    sys.path.insert(0, str(paths.MODULES_DIR / "utils"))
    from timeout_input import choisir_avec_timeout

    print("\n[TTS] Voix disponibles :")
    for k, v in VOIX_DISPONIBLES.items():
        print(f"  [{k:>2}] {v['label']}")

    choix = choisir_avec_timeout(
        options_dict=VOIX_DISPONIBLES,
        defaut=voix_defaut,
        timeout=10,
        message="Choisir voix"
    )
    return VOIX_DISPONIBLES.get(choix, VOIX_DISPONIBLES[voix_defaut])

def get_tts_path():
    """Chemin du moteur TTS externe (résolu via core/paths.py).
    Retourne un chemin même si le pack est absent (le fallback Edge est alors utilisé)."""
    t = paths.tts_path()
    return t if t else str(paths.XTTS_DIR)

def generer_chapitre_tts(ch_file, output_wav, moteur, voix, nom_projet, tts_path=None,
                         job_id: str = None, hf_voice_route: str | None = None,
                         hf_wait_for_network: bool = False):
    if tts_path is None:
        tts_path = get_tts_path()

    with open(ch_file, "r", encoding="utf-8") as f:
        texte = f.read()

    # Hugging Face est sélectionné par voix, comme Edge/XTTS/ElevenLabs.
    # Le fournisseur global ne doit pas remplacer silencieusement la voix
    # choisie dans l'édition.
    if str(moteur or "").lower() in {"huggingface", "hf"}:
        config = paths.lire_config() or {}
        tts_cfg = config.get("tts") or {}
        # Après un fallback ZeroGPU -> XTTS, conserver XTTS et la même voix pour
        # les chapitres suivants de ce projet, au lieu de revenir à Hugging Face.
        project_lock = _read_tts_project_lock(output_wav)
        if project_lock.get("engine") == "xtts":
            try:
                xtts_root = paths.tts_path()
                xtts_voice = str(project_lock.get("voice") or "xtts_clone_vwa_soft")
                log(f"Verrou de cohérence actif : XTTS / {project_lock.get('label') or xtts_voice}.", job_id)
                _publish_tts_runtime(output_wav, "xtts", xtts_voice, "running", "Synthèse en cours avec XTTS local verrouillé.")
                result = _generer_chapitre_tts_legacy(
                    texte, output_wav, "xtts", xtts_voice, nom_projet, str(xtts_root), job_id
                )
                _publish_tts_runtime(output_wav, "xtts", xtts_voice, "completed", "Dernier morceau terminé avec XTTS local.")
                return result
            except Exception as lock_error:
                log(f"XTTS verrouillé indisponible pour ce chapitre : {lock_error}", job_id)
                return None
        try:
            if hf_voice_route in {"public_then_personal", "personal_then_public", "public", "personal"}:
                config["tts"] = dict(config.get("tts") or {})
                config["tts"]["hf_voice_route"] = hf_voice_route
            config.setdefault("tts", {})["hf_wait_for_network"] = bool(hf_wait_for_network)
            from .hf_cloud import generate_huggingface_tts
            return generate_huggingface_tts(texte, output_wav, config, voice_key=voix)
        except Exception as e:
            message = str(e).lower()
            tts_cfg = (config.get("tts") or {}) if "config" in locals() else {}
            should_fallback = (
                _hf_quota_or_credits_exhausted(message)
            )
            if should_fallback:
                try:
                    xtts_root = paths.tts_path()
                    xtts_python = paths.tts_venv_python()
                    if not xtts_root or not xtts_python or not Path(xtts_python).is_file():
                        raise RuntimeError("Pack XTTS local absent ou incomplet.")

                    # Prend la voix XTTS configurée (Vwa Soft par défaut ici),
                    # sans remplacer les chapitres déjà terminés.
                    voice_id = str(
                        tts_cfg.get("hf_xtts_fallback_voice")
                        or (config.get("tts_voix") if "config" in locals() else "")
                        or "2"
                    )
                    from .voix_config import get_voix_config
                    voice_profile = get_voix_config(voice_id)
                    if str(voice_profile.get("moteur") or "").lower() != "xtts":
                        voice_profile = get_voix_config("2")
                    xtts_voice = str(voice_profile.get("voix") or "xtts_clone_vwa_soft")
                    _write_tts_project_lock(
                        output_wav, engine="xtts", voice=xtts_voice,
                        label=voice_profile.get("label", xtts_voice),
                        reason="huggingface_fallback",
                        locked_at=datetime.now().isoformat(timespec="seconds"),
                    )
                    log(
                        f"Hugging Face indisponible ({e}); secours XTTS local pour le chapitre courant "
                        f"avec {voice_profile.get('label', xtts_voice)}.",
                        job_id,
                    )
                    _publish_tts_runtime(output_wav, "xtts", xtts_voice, "running", "Fallback actif : synthèse en cours avec XTTS local.")
                    result = _generer_chapitre_tts_legacy(
                        texte, output_wav, "xtts", xtts_voice, nom_projet,
                        str(xtts_root), job_id,
                    )
                    _publish_tts_runtime(output_wav, "xtts", xtts_voice, "completed", "Morceau terminé avec XTTS local après fallback Hugging Face.")
                    return result
                except Exception as fallback_error:
                    log(f"Secours XTTS local échoué : {fallback_error}", job_id)
            log(f"Hugging Face TTS échoué : {e}", job_id)
            return None

    # --- REDIRECTION RUNPOD (uniquement si explicitement activée) ---
    runpod_cfg = (paths.lire_config() or {}).get("runpod_tts") or {}
    runpod_url = str(runpod_cfg.get("url") or "").strip()
    if bool(runpod_cfg.get("enabled")) and runpod_url and moteur.lower() in {"f5tts", "f5_tts", "xtts"}:
        try:
            import requests
            payload = {"text": texte, "voice": voix, "engine": moteur}
            resp = requests.post(f"{runpod_url}/generate", json=payload, timeout=300)
            if resp.status_code == 200:
                with open(output_wav, "wb") as f_out:
                    f_out.write(resp.content)
                return True
        except Exception as e:
            log(f"Erreur RunPod TTS: {e}")
    # --------------------------

    if moteur.lower() == "mms_ht":
        from .mms_ht_engine import generate
        return generate(texte, output_wav, rate=0.90)
    if moteur.lower() == "vits_ht":
        from .vits_ht_engine import generate
        return generate(texte, output_wav)
    if moteur.lower() in {"elevenlabs", "eleven"}:
        from .elevenlabs_engine import generate
        return generate(texte, output_wav, voice_id=voix)

    # F5 créole est un chemin explicite : l'ancien provider contenait un appel
    # factice et pouvait se replier vers une voix non créole.
    if moteur.lower() in {"f5tts", "f5_tts"}:
        if not F5TTS_AVAILABLE:
            log("F5-TTS créole indisponible (moteur ou modèle absent)", job_id)
            return None
        return generer_audio_f5tts_avec_fallback(texte, output_wav, voice_key=voix,
                                                  langue="ht", retry_count=2)

    # --- Try to use TTSProvider interface (Phase 2) ---
    if TTS_PROVIDER_AVAILABLE:
        try:
            return _generer_avec_tts_provider(texte, output_wav, moteur, voix, nom_projet, job_id)
        except Exception as e:
            log(f"  TTSProvider failed, falling back to legacy: {e}", job_id)
            # Fall through to legacy method

    # --- Legacy method via tts_total subprocess ---
    # ... (existing legacy code kept for compatibility)
    _publish_tts_runtime(output_wav, moteur, voix, "running", f"Synthèse en cours avec {moteur}.")
    result = _generer_chapitre_tts_legacy(texte, output_wav, moteur, voix, nom_projet, tts_path, job_id)
    _publish_tts_runtime(output_wav, moteur, voix, "completed", f"Dernier morceau terminé avec {moteur}.")
    return result


def _generer_avec_tts_provider(texte: str, output_wav: str, moteur: str, voix: str, nom_projet: str, job_id: str = None) -> str:
    """
    Generate TTS using the new TTSProvider interface.

    Returns path to generated WAV file or None on failure.
    """
    from tts_provider import (
        TTSProviderFactory, TTSEngine, VoiceConfig, get_voice_config_from_legacy
    )

    # Determine language from the selected voice. The former default "ht"
    # incorrectly made every XTTS French clone synthesize as Haitian Creole.
    try:
        from .voix_config import F5TTS_VOIX_PROFILS, VOIX_DISPONIBLES
        langue = F5TTS_VOIX_PROFILS.get(voix, {}).get("language")
        if not langue:
            selected = next((v for v in VOIX_DISPONIBLES.values() if v.get("voix") == voix), {})
            langue = selected.get("language")
        if not langue:
            langue = "en" if str(voix).startswith("en_") else "fr"
    except Exception:
        langue = "en" if str(voix).startswith("en_") else "fr"

    # Map legacy engine string to TTSEngine enum
    engine_map = {
        "xtts": TTSEngine.XTTS,
        "edge": TTSEngine.EDGE,
        "piper": TTSEngine.PIPER,
        "f5tts": TTSEngine.F5_TTS,
        "f5_tts": TTSEngine.F5_TTS,
    }
    engine = engine_map.get(moteur.lower(), TTSEngine.EDGE)

    # Get voice config from legacy system
    voice_config = get_voice_config_from_legacy(voix, langue)
    # Override engine if specified
    voice_config.engine = engine

    log(f"  Using TTSProvider: {engine.value} | Voice: {voix} | Lang: {langue}", job_id)

    # Use fallback chain: primary -> fallbacks
    if engine == TTSEngine.F5_TTS:
        # For F5-TTS, try F5 first, then Edge fallback
        fallback_engines = [TTSEngine.EDGE]
    else:
        # For others, use default fallback order
        fallback_engines = [e for e in TTSEngine if e != engine]

    result = TTSProviderFactory.synthesize_with_fallback(
        text=texte,
        voice_config=voice_config,
        output_path=output_wav,
        fallback_engines=fallback_engines
    )

    if result.success:
        log(f"  TTSProvider success: {result.engine_used.value} | Voice: {result.voice_used}", job_id)
        return result.output_path
    else:
        log(f"  TTSProvider failed: {result.error}", job_id)
        return None


def _generer_chapitre_tts_legacy(texte: str, output_wav: str, moteur: str, voix: str, nom_projet: str, tts_path: str, job_id: str = None) -> str:
    """
    Legacy TTS generation via tts_total subprocess.
    Kept for backward compatibility.
    """
    script_appel = f"""
import sys
sys.path.insert(0, r"{tts_path}")
from tts_total import initialiser_projet, generer_long_texte

initialiser_projet("{nom_projet}")
resultat = generer_long_texte(
    texte={repr(texte)},
    moteur="{moteur}",
    voice_key="{voix}",
    nom_fichier="{Path(output_wav).stem}"
)
print("RESULT:" + str(resultat))
"""
    script_tmp = paths.TEMP_DIR / "appel_tts.py"
    script_tmp.parent.mkdir(parents=True, exist_ok=True)
    with open(script_tmp, "w", encoding="utf-8") as f:
        f.write(script_appel)

    venv_python = f"{tts_path}\\venv\\Scripts\\python.exe"
    # Force UTF-8 dans le subprocess : quand stdout est un pipe (capture_output),
    # Python311 tombe sur la page de code locale (cp1252) et tts_total.py affiche
    # des caracteres unicode (✓ ✗ █) -> UnicodeEncodeError -> aucun RESULT.
    # En console interactive ca marche (API console Unicode), en pipe ca casse.
    env_utf8 = dict(os.environ)
    env_utf8["PYTHONIOENCODING"] = "utf-8"
    env_utf8["PYTHONUTF8"] = "1"
    try:
        result = subprocess.run(
            [venv_python, str(script_tmp)],
            capture_output=True,
            cwd=tts_path,
            env=env_utf8
        )
    except Exception as e:
        log(f"  Erreur subprocess TTS: {e}")
        return None

    # Garder les diagnostics de segmentation/validation XTTS avec le projet.
    # tts_total nettoie ses WAV temporaires après assemblage; sans cette trace,
    # on ne peut pas savoir ensuite combien de segments ont été régénérés.
    try:
        log_path = Path(output_wav).with_suffix(".tts.log")
        stdout_text = (result.stdout or b"").decode("utf-8", errors="replace")
        stderr_text = (result.stderr or b"").decode("utf-8", errors="replace")
        with log_path.open("w", encoding="utf-8") as stream:
            stream.write(f"engine={moteur}\nvoice={voix}\nexit_code={result.returncode}\n")
            stream.write("\n--- stdout ---\n")
            stream.write(stdout_text)
            if stderr_text:
                stream.write("\n--- stderr ---\n")
                stream.write(stderr_text)
    except OSError as e:
        log(f"  Journal TTS non sauvegardé: {e}")

    # Le moteur TTS tronque le nom de projet a 30 car. -> le dossier
    # reel n'est PAS toujours zacharie_<nom complet>. Le chemin exact est
    # renvoye sur la ligne "RESULT:<chemin>" par le script appele.
    chemin_reel = None
    try:
        stdout = (result.stdout or b"").decode("utf-8", errors="replace")
        for ligne in stdout.splitlines():
            if ligne.startswith("RESULT:"):
                chemin_reel = ligne[len("RESULT:"):].strip()
                break
    except Exception:
        pass

    if chemin_reel and Path(chemin_reel).exists():
        return chemin_reel

    # Fallback : chercher le dossier tronque zacharie_<prefixe>* le plus recent
    try:
        base = Path(tts_path)
        nom_safe = re.sub(r'[^a-zA-Z0-9_\-]', '_', nom_projet)[:30].lower()
        prefix = "zacharie_" + nom_safe
        for d in sorted(base.glob("zacharie_*"), key=lambda p: p.stat().st_mtime, reverse=True):
            if d.name.startswith(prefix):
                out = d / "output"
                if out.exists():
                    wavs = sorted(out.glob("*.wav"))
                    if wavs:
                        return str(wavs[-1])
    except Exception:
        pass

    return None

def main():
    project_path = sys.argv[1]
    # job_id can be passed as 3rd argument (optional)
    job_id = sys.argv[3] if len(sys.argv) > 3 else None
    pjson = os.path.join(project_path, "project.json")
    data = lire_json(pjson)

    log(f"Projet : {data['id']}", job_id)
    log(f"Sujet  : {data['sujet']}", job_id)

    # Choisir la voix
    voix_choix = sys.argv[2] if len(sys.argv) > 2 else None
    voix_choisie = VOIX_DISPONIBLES.get(voix_choix) if voix_choix else choisir_voix()
    if voix_choisie is None and voix_choix:
        from .voix_config import get_voix_config
        voix_choisie = get_voix_config(voix_choix)
    moteur = voix_choisie["moteur"]
    voix   = voix_choisie["voix"]
    log(f"Moteur : {moteur} | Voix : {voix}", job_id)

    chapitres = data.get("chapitres", [])
    if not chapitres:
        log("Aucun chapitre trouve dans project.json", job_id)
        sys.exit(1)

    data["etapes"]["audio"] = "en_cours"
    ecrire_json(pjson, data)

    succes_total = 0
    total_chapitres = len(chapitres)

    def verifier_annulation() -> None:
        if not job_id:
            return
        try:
            from modules.automation.cancellation import is_job_cancelled, OperationCancelledError
            if is_job_cancelled(job_id):
                data["etapes"]["audio"] = "annule"
                ecrire_json(pjson, data)
                raise OperationCancelledError(job_id)
        except ImportError:
            return

    def signaler_progression(index: int, chapitre: str, phase: str) -> None:
        """Publie une progression réelle : jamais 100 % avant la vidéo finale."""
        try:
            from modules.automation.progress import etape as progress_etape
            # L'audio occupe 25–50 % du pipeline long ; le montage reste à faire.
            pct = 25 + int(25 * max(0, index - 1) / max(1, total_chapitres))
            progress_etape(
                "audio", f"Génération TTS — chapitre {index}/{total_chapitres}", pct,
                f"{chapitre} : {phase}",
                sub_status={"items_completed": succes_total, "items_total": total_chapitres, "current_item": chapitre},
            )
        except Exception:
            pass

    def synthese_avec_battement(index: int, chapitre: str, **kwargs):
        """Exécute un moteur TTS bloquant tout en publiant un signe de vie."""
        import threading
        import time
        result, failure = {}, {}

        def _run():
            try:
                result["path"] = generer_chapitre_tts(**kwargs)
            except BaseException as exc:
                failure["error"] = exc

        worker = threading.Thread(target=_run, daemon=True)
        worker.start()
        started = time.monotonic()
        while worker.is_alive():
            worker.join(timeout=5)
            if worker.is_alive():
                elapsed = int(time.monotonic() - started)
                signaler_progression(index, chapitre, f"synthèse en cours — {elapsed}s")
        if failure:
            raise failure["error"]
        return result.get("path")

    for index, ch in enumerate(chapitres, 1):
        verifier_annulation()
        ch_id = ch["id"]
        signaler_progression(index, ch_id, "préparation")

        # Reprendre si deja genere
        audio_dest = os.path.join(project_path, "audio", f"{ch_id}.wav")
        # La présence du WAV ne suffit pas : un arrêt peut laisser un fichier
        # tronqué. FFprobe doit confirmer une vraie piste audio et une durée.
        ch_file = os.path.join(project_path, ch.get("script_file", f"chapters/{ch_id}.txt"))
        srt_dest = os.path.join(project_path, "audio", f"{ch_id}.srt")
        try:
            from modules.automation.resume_validation import audio_valid
            existing_audio_ok = audio_valid(audio_dest)
        except Exception:
            existing_audio_ok = os.path.exists(audio_dest) and os.path.getsize(audio_dest) > 44
        if existing_audio_ok:
            log(f"{ch_id} deja genere et valide, on saute.", job_id)
            assurer_srt_chapitre(ch_file, audio_dest, srt_dest, job_id)
            ch["statut_tts"] = "termine"
            succes_total += 1
            signaler_progression(index, ch_id, "déjà valide")
            continue
        if os.path.exists(audio_dest):
            log(f"{ch_id} WAV present mais invalide : regeneration.", job_id)

        # Les projets importés depuis un script personnel ancien pouvaient ne
        # contenir que l'id du chapitre. Le chemin est alors déterministe.
        log(f"Generation {ch_id} : {ch.get('titre', '')}", job_id)
        signaler_progression(index, ch_id, "synthèse en cours")

        # Un fournisseur cloud peut signaler un quota/réseau par exception.
        # Cette exception ne doit pas empêcher le fallback local prévu juste
        # après : on conserve les chapitres valides et on traite seulement le
        # chapitre courant avec le moteur de secours.
        try:
            chemin_wav = synthese_avec_battement(index, ch_id,
                ch_file=ch_file,
                output_wav=audio_dest,
                moteur=moteur,
                voix=voix,
                nom_projet=data["id"],
                job_id=job_id,
                hf_voice_route=str(data.get("tts_hf_voice_route") or "personal_then_public"),
                hf_wait_for_network=bool(data.get("tts_hf_wait_for_network", False)),
            )
        except Exception as exc:
            chemin_wav = None
            log(f"  {ch_id} echec moteur '{moteur}' : {type(exc).__name__}: {exc}", job_id)

        # Fallback automatique : si la voix demandee (ex. XTTS, lent/lourd)
        # echoue, on retente avec une voix Edge fiable (Henri FR).
        if not chemin_wav and moteur not in {"edge", "huggingface", "hf"}:
            log(f"  {ch_id} echec moteur '{moteur}' — fallback Edge Henri", job_id)
            try:
                chemin_wav = synthese_avec_battement(index, ch_id,
                    ch_file=ch_file,
                    output_wav=audio_dest,
                    moteur="edge",
                    voix="fr_FR_henri",
                    nom_projet=data["id"],
                    job_id=job_id
                )
            except Exception as exc:
                chemin_wav = None
                log(f"  {ch_id} echec fallback Edge : {type(exc).__name__}: {exc}", job_id)
            if chemin_wav:
                log(f"  {ch_id} genere avec fallback Edge (voix differente de la config)", job_id)

        # Le chemin reel du WAV est renvoye (le moteur tronque le nom de
        # projet a 30 car., on ne peut pas redeviner le dossier).
        if chemin_wav:
            try:
                if os.path.abspath(str(chemin_wav)) != os.path.abspath(audio_dest):
                    shutil.copy(chemin_wav, audio_dest)
                from modules.automation.resume_validation import audio_valid
                if not audio_valid(audio_dest):
                    raise RuntimeError("WAV généré invalide ou durée nulle")
                log(f"{ch_id} WAV valide dans audio/", job_id)

                srt_source = str(Path(chemin_wav)).replace(".wav", ".srt")
                if os.path.exists(srt_source):
                    if os.path.abspath(srt_source) != os.path.abspath(srt_dest):
                        shutil.copy(srt_source, srt_dest)
                    log(f"{ch_id} SRT copie vers audio/", job_id)
                assurer_srt_chapitre(ch_file, audio_dest, srt_dest, job_id)

                ch["statut_tts"] = "termine"
                succes_total += 1
            except Exception as e:
                log(f"{ch_id} WAV rejeté : {e}", job_id)
                ch["statut_tts"] = "echec"
                chemin_wav = None
        else:
            log(f"{ch_id} ECHEC generation", job_id)
            ch["statut_tts"] = "echec"

        # Sauvegarder progression apres chaque chapitre
        ecrire_json(pjson, data)
        signaler_progression(index, ch_id, "terminé" if chemin_wav else "échec")
        verifier_annulation()
        if not chemin_wav and moteur in {"huggingface", "hf"}:
            # Les chapitres suivants ne peuvent pas produire une vidéo complète
            # tant que la source HF est indisponible. S'arrêter ici conserve
            # les audios et morceaux HF déjà prêts, puis laisse le job
            # récupérable au lieu de répéter le même échec sur tout le script.
            log(f"{ch_id} : arrêt TTS au premier échec Hugging Face; reprise possible après rétablissement de la source.", job_id)
            break

    data["etapes"]["audio"] = "termine" if succes_total == len(chapitres) else "partiel"
    ecrire_json(pjson, data)

    log(f"Audio termine : {succes_total}/{len(chapitres)} chapitres", job_id)

if __name__ == "__main__":
    main()
