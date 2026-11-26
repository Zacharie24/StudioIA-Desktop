# -*- coding: utf-8 -*-
"""
web_edition.py — Edition video / shorts depuis l'interface web

Porte vers le web les fonctions d'edition du GUI PowerShell :
- Generateur de Shorts (non interactif, pilote par les parametres du formulaire)
- Vignettes (thumbnails) standalone
- Clonage de voix (re-expose voice_cloner)
- Liste des projets shorts

Chaque generation ecrit sa progression dans modules/automation/progress.py,
affichee dans la barre de progression de la page /edition et /automation.
"""

import json
import os
import re
import sys
import time
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(_rac))
    from core import paths

from core.profiles.content_profiles import (
    normalize_content_type,
    resolve_content_profile,
    stamp_project_profile,
)
from modules.automation.job_state import atomic_write_json


def _lire_config():
    # Config EFFECTIVE (utilisateur en installé, embarquée + locale en source) :
    # les chemins projets/musique/assets sont résolus par paths.py, plus jamais
    # depuis des chemins absolus stockés dans la config.
    return paths.lire_config()


def _ecrire_json(path: str | Path, data) -> None:
    """Persist JSON atomically; project recovery relies on complete files."""
    atomic_write_json(path, data)


def _sauver_miniature_utilisateur(project_path: Path, image_bytes: bytes) -> Path:
    """Validate and normalize a user-provided long-video thumbnail to PNG."""
    import io
    from PIL import Image, ImageOps

    if not image_bytes or len(image_bytes) > 2 * 1024 * 1024:
        raise ValueError("La miniature doit peser au maximum 2 Mo.")
    try:
        with Image.open(io.BytesIO(image_bytes)) as source:
            source.verify()
        with Image.open(io.BytesIO(image_bytes)) as source:
            image_format = str(source.format or "").upper()
            if image_format not in {"PNG", "JPEG"}:
                raise ValueError("Choisis une image PNG ou JPEG.")
            image = ImageOps.exif_transpose(source).copy()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("La miniature fournie ne peut pas être lue.") from exc
    if image.width < 640 or image.height < 360:
        raise ValueError("La miniature doit mesurer au moins 640 × 360 pixels.")
    if abs((image.width / image.height) - (16 / 9)) > 0.08:
        raise ValueError("La miniature doit être au format paysage 16:9.")
    if image.mode not in {"RGB", "RGBA"}:
        image = image.convert("RGBA" if "transparency" in image.info else "RGB")
    target_dir = project_path / "thumbnail"
    target_dir.mkdir(parents=True, exist_ok=True)
    suffix = ".jpg" if image_format == "JPEG" else ".png"
    target = target_dir / f"thumbnail{suffix}"
    temporary = target.with_suffix(target.suffix + ".tmp")
    if image_format == "JPEG":
        image = image.convert("RGB")
        image.save(temporary, format="JPEG", quality=94, optimize=True)
    else:
        image.save(temporary, format="PNG", optimize=True)
    temporary.replace(target)
    return target


def log(msg):
    print(f"[WEB-EDITION] {msg}")


def _enregistrer_credits_visuels(projet_path: Path, project_meta: dict, medias) -> None:
    """Conserve les crédits Openverse des visuels locaux pour la description."""
    try:
        from modules.images.visual_library import metadata_for_image
        credits = list(project_meta.get("media_credits") or [])
        known = {str(item.get("source_page") or item.get("source_url") or "") for item in credits}
        for media in (medias if isinstance(medias, (list, tuple)) else [medias]):
            if not media:
                continue
            metadata = metadata_for_image(media)
            if not metadata.get("credit"):
                continue
            key = str(metadata.get("source_page") or metadata.get("source_url") or "")
            if key and key not in known:
                credits.append({
                    "provider": "openverse",
                    "credit": metadata.get("credit"),
                    "source_page": metadata.get("source_page"),
                    "source_url": metadata.get("source_url"),
                    "license_url": metadata.get("license_url"),
                })
                known.add(key)
        if credits:
            project_meta["media_credits"] = credits
            _ecrire_json(projet_path / "project.json", project_meta)
    except Exception as exc:
        log(f"Crédits visuels non lus (non bloquant): {exc}")


def _description_avec_credits(description: str, projet_path: Path) -> str:
    try:
        from services.media.credits import append_credits_to_description
        return append_credits_to_description(description, projet_path)
    except Exception as exc:
        log(f"Crédits visuels non ajoutés à la description: {exc}")
        return description


def _slug(txt, longueur=25):
    return re.sub(r"[^a-z0-9_]", "_", txt.lower())[:longueur].strip("_") or "sans_nom"


def _projects_root(export_destination: str = "") -> Path:
    """Résout une seule racine pour tous les artefacts d'un projet web.

    Le choix du formulaire prime ; sinon la configuration Zach Prod sert de
    défaut. Les fichiers d'un projet ne sont jamais répartis entre deux racines.
    """
    config = _lire_config()
    # La configuration moderne est stockée sous ``unified.pipeline`` ; les
    # anciennes installations utilisent encore ``pipeline`` à la racine.
    pipeline_config = config.get("pipeline") or (config.get("unified", {}) or {}).get("pipeline", {}) or {}
    configured = pipeline_config.get("export_destination_default", "")
    selected = str(export_destination or configured).strip()
    root = Path(selected).expanduser() if selected else paths.PROJECTS_DIR
    root.mkdir(parents=True, exist_ok=True)
    return root


def _channel_settings(channel_profile_id: str) -> dict:
    """Lit un profil de chaîne sans jamais mélanger ses secrets OAuth au projet."""
    try:
        # Un formulaire sans valeur explicite doit utiliser le profil actif,
        # pas le compte OAuth historique ``default``.
        from core.channels.context import active_channel
        return active_channel(channel_profile_id)
    except Exception as exc:
        log(f"Profil de chaîne indisponible ({channel_profile_id}): {exc}")
        return {}


def _normaliser_destinations_publication(raw, default_youtube_account="default") -> dict:
    """Normalise les destinations choisies dans Édition.

    Un profil éditorial ne décide pas à lui seul où une vidéo est envoyée :
    l'utilisateur choisit explicitement chaque compte dans le formulaire. Les
    anciens appels avec ``auto_upload=True`` restent compatibles et envoient
    seulement vers le compte YouTube historique.
    """
    raw = raw if isinstance(raw, dict) else {}
    result = {}
    for platform in ("youtube", "tiktok", "facebook"):
        item = raw.get(platform) if isinstance(raw.get(platform), dict) else {}
        result[platform] = {
            "enabled": bool(item.get("enabled", False)),
            "account_id": str(item.get("account_id") or "").strip(),
        }
    if result["youtube"]["enabled"] and not result["youtube"]["account_id"]:
        result["youtube"]["account_id"] = str(default_youtube_account or "default")
    return result


def _a_des_destinations(destinations: dict) -> bool:
    return any(bool((destinations.get(platform) or {}).get("enabled"))
               for platform in ("youtube", "tiktok", "facebook"))


# ---------------------------------------------------------------
# SHORTS
# ---------------------------------------------------------------

def generer_shorts_via_web(sujet, type_contenu="priere", langue="fr",
                           duree_sec=60, nb_shorts=5, voix_choix="3",
                           intro_mode="ai_generated", intro_selected_id="",
                           export_destination="", script_texte="", mode_visuel="mix",
                           scripts_personnels=None, titres_personnels=None, personnes_personnelles=None, auto_upload=False,
                           videos_par_jour=2, heures_publication=None,
                           skip_script_review=False, channel_profile_id="", publish_targets=None,
                           hf_voice_route="personal_then_public", hf_wait_for_network=False):
    """
    Genere des Shorts de bout en bout (plan -> script -> audio -> video -> vignette)
    de facon non interactive, avec progression.

    Args:
        intro_mode: "human_selected" | "ai_generated" | "none"
        intro_selected_id: ID de l'intro choisie si human_selected
        export_destination: dossier d'export personnalisé (vide = défaut)

    Returns:
        dict: {"ok": bool, "projet": str, "chemin": str, "nb_ok": int, "nb_total": int,
               "videos": [str], "erreur": str}
    """
    from modules.automation.progress import init as progress_init
    from modules.automation.progress import etape as progress_etape
    from modules.automation.progress import terminer_etape as progress_terminer
    from modules.automation.progress import fin as progress_fin
    from modules.automation.progress import get as progress_get
    from modules.automation.progress import set_active_job_machine
    from modules.automation.progress import set_script_review_waiting

    from modules.shorts.generate_shorts import (
        generer_plan_shorts, generer_script_short, nettoyer_intro_ia,
        generer_audio_short, generer_srt_for_short, generer_thumbnail_short,
        creer_video_short, choisir_media_short, choisir_medias_short, generer_musique_fond_projet,
    )
    from modules.video.gen_shotcut import generer_mlt_for_short, generer_mlt

    config = _lire_config()
    from modules.tts.voix_config import get_voix_config, get_voix_label
    voix_selectionnee = get_voix_config(str(voix_choix or "3"))
    voix_label = get_voix_label(str(voix_choix or "3"))
    hf_voice_route = hf_voice_route if hf_voice_route in {"public_then_personal", "personal_then_public", "public", "personal"} else "personal_then_public"
    # L'endpoint HTTP a déjà créé le job et son token. Ne pas le remplacer
    # dans le thread de travail ; l'appel direct reste néanmoins supporté.
    if not progress_get().get("en_cours"):
        progress_init()

    resultat = {
        "ok": False, "projet": "", "chemin": "", "nb_ok": 0, "nb_total": nb_shorts,
        "videos": [], "erreur": None
    }

    try:
        type_contenu = normalize_content_type(type_contenu)
        content_profile = resolve_content_profile(type_contenu)
        channel_settings = _channel_settings(channel_profile_id)
        from core.channels.context import channel_language, channel_snapshot
        # Le profil gagné par l'interface est l'autorité pour le projet : une
        # sélection de chaîne anglaise ne peut pas laisser un ancien "fr"
        # résiduel traverser jusqu'au générateur.
        if channel_settings:
            langue = channel_language(channel_settings, langue)
        publish_targets = _normaliser_destinations_publication(
            publish_targets, channel_settings.get("youtube_account_id") or "default")
        # Compatibilité avec la case YouTube des anciennes versions.
        if auto_upload and not _a_des_destinations(publish_targets):
            publish_targets["youtube"] = {
                "enabled": True,
                "account_id": str(channel_settings.get("youtube_account_id") or "default"),
            }
        if not export_destination:
            export_destination = str(channel_settings.get("output_root") or "")
        script_texte = script_texte.strip()
        # Plusieurs scripts personnels correspondent strictement, dans l'ordre,
        # aux Shorts demandés. L'ancien champ unique reste compatible et crée
        # volontairement un seul Short.
        scripts_personnels = [str(item).strip() for item in (scripts_personnels or [])]
        heures_publication = [h for h in (heures_publication or ["08:00", "18:00"]) if h]
        titres_personnels = [str(item).strip() for item in (titres_personnels or [])]
        personnes_personnelles = [str(item).strip() for item in (personnes_personnelles or [])]
        scripts_personnels = [item for item in scripts_personnels if item]
        if personnes_personnelles:
            personnes_personnelles = (personnes_personnelles + [""] * nb_shorts)[:nb_shorts]
            for index, person in enumerate(personnes_personnelles, 1):
                if person and not re.fullmatch(r"@?[A-Za-z0-9._-]{2,100}", person):
                    raise ValueError(f"Short {index}: le @handle PERSONNE est invalide.")
        if scripts_personnels:
            if len(scripts_personnels) != nb_shorts:
                raise ValueError(
                    f"{nb_shorts} Shorts demandés mais {len(scripts_personnels)} scripts personnels fournis"
                )
            while len(titres_personnels) < nb_shorts:
                titres_personnels.append("")
        elif script_texte:
            nb_shorts = 1
        # Une racine unique : scripts, audio, images, SRT, miniatures, musique,
        # exports et états vivent tous sous le même dossier de projet.
        projects_path = _projects_root(export_destination)
        shorts_id = f"shorts_{_slug(sujet)}_{int(time.time())}"
        shorts_path = projects_path / shorts_id
        (shorts_path / "scripts").mkdir(parents=True, exist_ok=True)
        (shorts_path / "audio").mkdir(exist_ok=True)
        (shorts_path / "export" / "shorts").mkdir(parents=True, exist_ok=True)
        (shorts_path / "thumbnails").mkdir(exist_ok=True)
        resultat["projet"] = shorts_id
        resultat["chemin"] = str(shorts_path)

        project_meta = stamp_project_profile({
            "id": shorts_id, "sujet": sujet, "langue": langue,
            "type_contenu": type_contenu, "duree_sec": int(duree_sec),
            "channel_profile_id": str(channel_profile_id or ""),
            "channel_name": str(channel_settings.get("name") or ""),
            "channel_snapshot": channel_snapshot(channel_settings),
            "youtube_account_id": str(publish_targets["youtube"].get("account_id") or channel_settings.get("youtube_account_id") or "default"),
            "youtube_channel_id": str(channel_settings.get("youtube_channel_id") or ""),
            "mode_visuel": mode_visuel if mode_visuel in ("images", "videos", "mix", "hf_images", "local_images") else "mix",
            "racine_projets": str(projects_path), "export_destination": str(projects_path),
            "tts": {
                "voice_id": str(voix_choix or "3"), "label": voix_label,
                "engine": voix_selectionnee.get("moteur", ""),
                "voice_key": voix_selectionnee.get("voix", ""),
                # Une voix est verrouillée pour tout le projet. Une panne est
                # signalée clairement plutôt que de changer de timbre au milieu
                # d'un lot.
                "strict": True,
                "fallback": "",
            },
            "tts_hf_voice_route": hf_voice_route,
            "tts_hf_wait_for_network": bool(hf_wait_for_network),
            "youtube": {
                "auto_upload": bool(publish_targets["youtube"].get("enabled")),
                "videos_par_jour": max(1, int(videos_par_jour or 2)),
                "heures_publication": heures_publication,
            },
            "personnes_ciblees": personnes_personnelles,
            "publish_targets": publish_targets,
            "content_profile": content_profile,
            "statut": "en_cours", "etapes": {"script": "en_attente", "audio": "en_attente", "video": "en_attente"},
        })
        _ecrire_json(shorts_path / "project.json", project_meta)

        # Même contrat que les vidéos longues : le job existe dès le plan et
        # l'arrêt demandé est conservé jusqu'à ce que l'appel courant termine.
        from modules.automation.job_state import JobStateMachine
        from modules.automation.cancellation import get_cancellation_token
        active_job_id = str(progress_get().get("job_id") or "")
        job_machine = JobStateMachine(shorts_id, "short", active_job_id, project_dir=shorts_path)
        job_machine.demarrer("Préparation des Shorts")
        job_machine.commencer_generation("Génération du lot de Shorts")
        set_active_job_machine(job_machine)
        get_cancellation_token(job_machine.job_id, create=True)

        def verifier_annulation():
            token = get_cancellation_token(job_machine.job_id, create=False)
            if token:
                token.throw_if_cancelled()

        # 1. Plan (titres)
        from modules.content.channel_performance import performance_context
        performance_prompt, evidence = performance_context(
            project_meta.get("youtube_account_id"), "short", langue,
            expected_channel_id=project_meta.get("youtube_channel_id", ""), projects_root=projects_path)
        project_meta["editorial_evidence"] = evidence
        _ecrire_json(shorts_path / "project.json", project_meta)
        verifier_annulation()
        progress_etape("shorts", "Generation des titres (plan)...", 5, f"Sujet: {sujet[:50]}")
        titres = (
            [titres_personnels[index - 1] or f"{sujet} — Short {index}" for index in range(1, nb_shorts + 1)]
            if scripts_personnels else
            ([sujet] if script_texte else generer_plan_shorts(sujet, nb_shorts, type_contenu, langue, references_chaine=performance_prompt))
        )
        verifier_annulation()
        if not titres:
            raise RuntimeError("Aucun titre genere par l'IA (Ollama indisponible ?)")
        plan = {
            "id": shorts_id, "sujet": sujet, "langue": langue,
            "type_contenu": type_contenu, "content_profile": content_profile,
            "duree_sec": duree_sec,
            "nb_shorts": nb_shorts, "titres": titres, "statut": "en_cours"
        }
        _ecrire_json(shorts_path / "plan.json", plan)
        progress_terminer("shorts", "termine", f"{len(titres)} titres generes")

        # 2. Musique de fond (ComposIA ou fallback)
        verifier_annulation()
        progress_etape("shorts", "Generation musique de fond...", 8)
        musique = generer_musique_fond_projet(shorts_path, sujet, type_contenu, config)
        verifier_annulation()
        if musique:
            log(f"  Musique de fond prete: {Path(musique).name}")
        progress_terminer("shorts", "termine", "Musique de fond prete")

        # 3. Boucle sur chaque short - PHASE 1: Génération de tous les scripts
        # Progression FINE : le pct n'avançait qu'entre deux shorts — or un
        # short (script Ollama sur CPU ~2 min + audio TTS + montage) dure
        # plusieurs minutes, donc la barre semblait figée. On subdivise chaque
        # short en étapes (script -> audio -> srt/image -> vidéo -> vignette)
        # pour que l'interface avance en continu et qu'on distingue « en cours »
        # de « bloqué ».

        # --- PHASE 1: Génération de tous les scripts (avec checkpoint revue possible) ---
        progress_etape("shorts", "Generation des scripts...", 10, f"{len(titres)} shorts à générer")
        scripts_data = []
        from modules.content.natural_style import channel_references
        references_chaine = channel_references(
            projects_path, project_meta.get("youtube_account_id"),
            type_contenu, langue, exclude=shorts_path)
        references_chaine += performance_prompt
        nb = len(titres)
        # Le détail de progression doit refléter le vrai fournisseur. L'ancien
        # texte « script (Ollama) » était écrit en dur et induisait en erreur
        # lorsque le profil Hugging Face ou OpenAI était sélectionné.
        try:
            from modules.llm import _config_llm
            fournisseur_script, _ = _config_llm()
        except Exception:
            fournisseur_script = "llm"
        libelles_fournisseur = {
            "huggingface": "Hugging Face",
            "openai": "OpenAI",
            "omniroute": "OmniRoute",
            "ollama": "Ollama local",
        }
        detail_script = f"script ({libelles_fournisseur.get(fournisseur_script, fournisseur_script)})..."
        for i, titre in enumerate(titres, 1):
            verifier_annulation()
            pct = 10 + int(60 * i / nb)  # 10-70% pour scripts
            progress_etape("shorts", f"Short {i}/{nb} : {titre[:45]}", pct, detail_script)

            nom_safe = _slug(titre, 30)
            script_path = shorts_path / "scripts" / f"short_{i:02d}.txt"
            audio_path = shorts_path / "audio" / f"short_{i:02d}.wav"
            video_path = shorts_path / "export" / "shorts" / f"short_{i:02d}_{nom_safe}.mp4"
            thumb_path = shorts_path / "thumbnails" / f"short_{i:02d}.png"

            # Script
            script = (
                scripts_personnels[i - 1] if scripts_personnels else
                (script_texte if script_texte else generer_script_short(titre, sujet, type_contenu, langue, duree_sec,
                                                                      references_chaine=references_chaine))
            )
            if not (scripts_personnels or script_texte):
                script = nettoyer_intro_ia(script)
            script_path.write_text(script, encoding="utf-8")
            log(f"  Short {i}: script {len(script.split())} mots")

            scripts_data.append({
                "numero": i,
                "titre": titre,
                "texte": script,
                "personne_ciblee": personnes_personnelles[i - 1] if i <= len(personnes_personnelles) else "",
                "script_path": str(script_path),
                "audio_path": str(audio_path),
                "video_path": str(video_path),
                "thumb_path": str(thumb_path),
                "image": None,  # sera choisi plus tard
            })

        progress_terminer("shorts", "termine", f"{len(scripts_data)} scripts generes")
        job_machine.script_pret(f"{len(scripts_data)} scripts générés")
        try:
            from modules.content.humanizer_guard import report as humanizer_report
            project_meta["humanizer"] = humanizer_report(
                "\n\n".join(item["texte"] for item in scripts_data), langue, type_contenu)
            _ecrire_json(shorts_path / "project.json", project_meta)
        except Exception as humanizer_error:
            log(f"Rapport Humanizer Shorts ignoré : {humanizer_error}")

        # --- CHECKPOINT REVUE SCRIPT SHORTS (optionnel) ---
        try:
            from modules.config.unified_config import get_config
            unified_cfg = get_config()
            if unified_cfg.pipeline.script_review_enabled and not skip_script_review:
                # Exporter pour revue
                from modules.shorts.script_review_shorts import exporter_shorts_pour_revue
                exporter_shorts_pour_revue(str(shorts_path))
                log("  Export revue Shorts effectué")

                # Mettre à jour plan.json avec statut attente revue
                plan["statut"] = "en_attente_revue_script"
                _ecrire_json(shorts_path / "plan.json", plan)

                # Mettre à jour l'état global progress pour que le frontend détecte le checkpoint
                set_script_review_waiting(
                    message="Scripts générés — en attente de validation utilisateur",
                    pct=70,
                    project_id=shorts_id
                )
                job_machine.script_pret(
                    "Scripts générés — en attente de validation utilisateur", avec_revue=True)

                progress_etape("shorts", "Scripts generes — en attente de validation utilisateur", 70, "Ouvre l'onglet Edition pour revoir les scripts puis valide")
                # Attendre l'approbation via API /api/automation/shorts-script-review/{project_id}
                return {
                    "ok": True,
                    "projet": shorts_id,
                    "chemin": str(shorts_path),
                    "nb_ok": 0,
                    "nb_total": nb_shorts,
                    "videos": [],
                    "erreur": None,
                    "en_attente_revue_script": True,
                    "message": "Scripts Shorts générés — en attente de validation"
                }
        except Exception as e:
            log(f"  Export revue Shorts échoué (continue sans revue): {e}")

        # --- PHASE 2: Audio, vidéo, vignette pour chaque short ---
        job_machine.script_approuve("Scripts validés — génération des médias")
        job_machine.voix_generation("Génération des voix des Shorts")
        progress_etape("shorts", "Generation audio/video/vignette...", 70)
        succes = 0
        video_errors = []
        for i, sh_data in enumerate(scripts_data, 1):
            verifier_annulation()
            pct_debut = 70 + int(25 * (i - 1) / nb)
            pct_fin   = 70 + int(25 * i / nb)

            def _sous(frac, message, detail=""):
                progress_etape("shorts", message,
                               int(pct_debut + frac * (pct_fin - pct_debut)), detail)

            _sous(0.0, f"Short {i}/{nb} : {sh_data['titre'][:45]}", "audio (TTS)...")

            titre = sh_data["titre"]
            script = sh_data["texte"]
            script_path = Path(sh_data["script_path"])
            audio_path = Path(sh_data["audio_path"])
            video_path = Path(sh_data["video_path"])
            thumb_path = Path(sh_data["thumb_path"])

            # Audio (TTS via le venv du pack XTTS résolu par core/paths)
            _sous(0.35, f"Short {i}/{nb} : script OK — audio (TTS)...")
            try:
                ok_audio = generer_audio_short(script, str(audio_path), langue, voix_choix,
                                               hf_voice_route=hf_voice_route,
                                               hf_wait_for_network=hf_wait_for_network)
            except Exception as e:
                log(f"  Short {i}: echec audio: {e}")
                ok_audio = False
            if not ok_audio or not audio_path.exists():
                fallback_reason = getattr(generer_audio_short, "last_result", {}).get("reason", "")
                raise RuntimeError(
                    f"Short {i}: la voix sélectionnée '{voix_label}' "
                    f"({voix_selectionnee.get('moteur')}/{voix_selectionnee.get('voix')}) a échoué. "
                    f"Aucun audio de remplacement n’a été produit. {fallback_reason}".strip()
                )

            tts_manifest_path = shorts_path / "tts_manifest.json"
            try:
                tts_manifest = json.loads(tts_manifest_path.read_text(encoding="utf-8")) if tts_manifest_path.exists() else {"items": []}
                tts_manifest["requested"] = project_meta["tts"]
                actual_tts = getattr(generer_audio_short, "last_result", {})
                tts_manifest.setdefault("items", []).append({
                    "short": i, "audio": str(audio_path.relative_to(shorts_path)),
                    "engine": actual_tts.get("engine", voix_selectionnee.get("moteur", "")),
                    "voice_key": actual_tts.get("voice_key", voix_selectionnee.get("voix", "")),
                    "fallback": bool(actual_tts.get("fallback", False)),
                    "fallback_reason": actual_tts.get("reason", ""),
                })
                _ecrire_json(tts_manifest_path, tts_manifest)
            except Exception as manifest_error:
                log(f"  Short {i}: manifeste TTS non écrit: {manifest_error}")

            # SRT sous-titres
            _sous(0.60, f"Short {i}/{nb} : audio OK — sous-titres + image...")
            try:
                generer_srt_for_short(str(audio_path), script, str(audio_path).replace(".wav", ".srt"))
            except Exception as e:
                log(f"  Short {i}: srt ignore: {e}")

            # Le choix de l'utilisateur est strict : le mode vidéos ne bascule
            # jamais silencieusement sur une image statique.
            # La recherche/téléchargement d'un clip réseau ne doit jamais
            # immobiliser tout le lot. Après ce délai on monte avec l'image
            # locale de secours, sans perdre l'audio déjà valide.
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                visual_context = f"{titre}. {script[:420]}"
                media_timeout = 150 if project_meta["mode_visuel"] == "hf_images" else 45
                media = pool.submit(choisir_medias_short, visual_context, langue, project_meta["mode_visuel"], shorts_path).result(timeout=media_timeout)
            except FuturesTimeoutError:
                if project_meta["mode_visuel"] == "hf_images":
                    raise RuntimeError(f"Short {i}: Hugging Face n'a pas fourni les images dans le délai; réessaie ou choisis la bibliothèque locale.")
                log(f"  Short {i}: recherche média > 45 s — repli image locale")
                media = choisir_medias_short(sujet, langue, "images", shorts_path)
            except Exception as e:
                if project_meta["mode_visuel"] == "hf_images":
                    raise RuntimeError(f"Short {i}: génération d'images Hugging Face échouée: {e}") from e
                log(f"  Short {i}: sélection média échouée: {e}")
                media = choisir_medias_short(sujet, langue, "images", shorts_path)
            finally:
                # Ne pas attendre un fournisseur réseau coincé : le thread
                # est daemonisé par l'exécuteur et le pipeline continue avec
                # un média local sûr.
                pool.shutdown(wait=False, cancel_futures=True)
            if not media:
                if project_meta["mode_visuel"] == "hf_images":
                    raise RuntimeError(f"Short {i}: Hugging Face n'a généré aucun visuel; aucun fond répété n'a été utilisé.")
                media = choisir_medias_short(sujet, langue, "images", shorts_path)
                if media:
                    log(f"  Short {i}: média demandé absent — image locale de secours utilisée")
                else:
                    raise RuntimeError(f"Short {i}: aucun média local utilisable")
            _enregistrer_credits_visuels(shorts_path, project_meta, media)

            # Video
            _sous(0.85, f"Short {i}/{nb} : montage video (ffmpeg)...")
            try:
                ok_video = creer_video_short(
                    str(audio_path), media, str(video_path), titre, config,
                    shorts_path=str(shorts_path), langue=langue, duree_sec=duree_sec
                )
            except Exception as e:
                log(f"  Short {i}: echec video: {e}")
                video_errors.append(f"Short {i}: montage vidéo — {str(e)[:240]}")
                ok_video = False
            if not ok_video or not video_path.exists():
                log(f"  Short {i}: ECHEC video")
                if not any(x.startswith(f"Short {i}:") for x in video_errors):
                    video_errors.append(f"Short {i}: FFmpeg n'a produit aucun MP4 valide")
                continue

            # Vignette
            _sous(0.95, f"Short {i}/{nb} : vignette...")
            try:
                generer_thumbnail_short(titre, str(thumb_path))
            except Exception as e:
                log(f"  Short {i}: vignette ignoree: {e}")

            # Projet Shotcut (.mlt portable) — meme etape que le chemin CLI.
            # C'est un BONUS : un echec ne doit pas faire perdre le short.
            _sous(0.98, f"Short {i}/{nb} : projet Shotcut...")
            try:
                generer_mlt_for_short(str(shorts_path), i, titre, str(audio_path),
                                      media[0] if isinstance(media, list) else media, str(video_path), config)
            except Exception as e:
                log(f"  Short {i}: projet Shotcut ignore: {e}")

            resultat["videos"].append(str(video_path))
            if publish_targets["youtube"].get("enabled"):
                from datetime import datetime, timedelta, timezone
                from modules.youtube_analyzer.youtube_upload import upload_video
                jour = (i - 1) // max(1, int(videos_par_jour)) + 1
                heure = heures_publication[(i - 1) % len(heures_publication)]
                local = datetime.now().replace(hour=int(heure[:2]), minute=int(heure[3:]), second=0, microsecond=0) + timedelta(days=jour)
                publication = local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                up = upload_video(
                    str(video_path), titre, _description_avec_credits(script, shorts_path), tags=["priere", "chretien", "foi"],
                    publish_at=publication, chemin_thumbnail=str(thumb_path),
                    account_id=str(publish_targets["youtube"].get("account_id") or "default"),
                )
                if not up.get("ok"):
                    # L'absence d'OAuth ne doit jamais supprimer ni invalider
                    # une vidéo locale déjà terminée. Elle reste exportée et
                    # pourra être envoyée après authentification.
                    resultat.setdefault("uploads_en_attente", []).append({
                        "video": str(video_path), "titre": titre,
                        "publication_prevue": publication,
                        "erreur": up.get("erreur", "Upload non effectué")
                    })
                    log(f"  Short {i}: export local terminé, upload en attente ({up.get('erreur', '?')})")
                else:
                    resultat.setdefault("uploads", []).append(up)
                    if up.get("thumbnail_ok"):
                        log(f"  Short {i}: miniature confirmée par YouTube.")
                    else:
                        log(f"  Short {i}: vidéo envoyée, mais miniature non confirmée — {up.get('thumbnail_error') or 'raison inconnue'}")
                    person = scripts_data[i - 1].get("personne_ciblee", "")
                    if person and up.get("video_id"):
                        try:
                            from modules.youtube_analyzer.comment_reply_scheduler import enqueue_reply, generate_reply
                            reply = generate_reply(langue, titre, f"https://youtu.be/{up['video_id']}")
                            queued = enqueue_reply(
                                account_id=str(publish_targets["youtube"].get("account_id") or "default"),
                                target_video_id=str(up["video_id"]), target_title=titre,
                                not_before=publication, person_handle=person,
                                language=langue, reply_text=reply, source="edition_tag",
                            )
                            resultat.setdefault("reponses_programmees", []).append({
                                "video_id": up["video_id"], "personne": person,
                                "job_id": queued.get("job_id", ""), "status": queued.get("status", "error"),
                                "erreur": queued.get("error", ""),
                            })
                        except Exception as reply_error:
                            resultat.setdefault("reponses_programmees", []).append({
                                "video_id": up.get("video_id"), "personne": person,
                                "status": "error", "erreur": str(reply_error)[:300],
                            })
                if up.get("thumbnail_ok") is False:
                    log(f"  Short {i}: vidéo uploadée mais miniature non confirmée — "
                        f"{up.get('thumbnail_error', '?')}")
            # TikTok est volontairement envoyé dans les brouillons : le droit
            # actuel de l'application est video.upload, pas video.publish.
            if publish_targets["tiktok"].get("enabled"):
                try:
                    from modules.tiktok.tiktok_platform import publish_video as publish_tiktok
                    up = publish_tiktok(
                        str(publish_targets["tiktok"].get("account_id") or ""),
                        video_path, titre, privacy_level="SELF_ONLY")
                    resultat.setdefault("tiktok_uploads", []).append({"video": str(video_path), **up})
                    log(f"  Short {i}: envoyé à TikTok comme brouillon")
                except Exception as exc:
                    resultat.setdefault("tiktok_en_attente", []).append({
                        "video": str(video_path), "titre": titre, "erreur": f"{type(exc).__name__}: {exc}"})
                    log(f"  Short {i}: TikTok en attente ({exc})")
            if publish_targets["facebook"].get("enabled"):
                try:
                    from modules.facebook.facebook_platform import publish_video as publish_facebook
                    account_id = str(publish_targets["facebook"].get("account_id") or "")
                    up = publish_facebook(account_id, video_path, titre, script, as_draft=True)
                    resultat.setdefault("facebook_uploads", []).append({"video": str(video_path), **up})
                    log(f"  Short {i}: envoyé à Facebook comme brouillon")
                except Exception as exc:
                    resultat.setdefault("facebook_en_attente", []).append({
                        "video": str(video_path), "titre": titre, "erreur": f"{type(exc).__name__}: {exc}"})
                    log(f"  Short {i}: Facebook en attente ({exc})")
            succes += 1
            log(f"  Short {i} OK : {video_path.name}")

        plan["statut"] = "termine"
        _ecrire_json(shorts_path / "plan.json", plan)

        resultat["nb_ok"] = succes
        resultat["ok"] = succes > 0
        if succes == 0:
            detail = " | ".join(video_errors[:3]) or "Aucun MP4 n'a été produit après les audios."
            resultat["erreur"] = f"Aucun short généré. Cause(s) : {detail}"
        # Les destinations et leurs résultats restent avec le lot : Atelier
        # peut ainsi reprendre seulement l'envoi qui a échoué, sans deviner la
        # chaîne à partir du profil éditorial.
        try:
            all_succeeded = succes == nb
            project_meta["statut"] = "termine" if all_succeeded else ("partiel" if succes else "erreur")
            project_meta.setdefault("etapes", {}).update({
                "script": "termine",
                "audio": "termine" if succes else "erreur",
                "video": "termine" if all_succeeded else ("partiel" if succes else "erreur"),
            })
            project_meta["publish_targets"] = publish_targets
            project_meta["publications"] = {
                key: resultat.get(key, [])
                for key in ("uploads", "uploads_en_attente", "reponses_programmees", "tiktok_uploads", "tiktok_en_attente", "facebook_uploads", "facebook_en_attente")
                if resultat.get(key)
            }
            if _a_des_destinations(publish_targets):
                project_meta.setdefault("etapes", {})["upload"] = (
                    "termine" if any(resultat.get(key) for key in ("uploads", "tiktok_uploads", "facebook_uploads"))
                    else "en_attente")
            _ecrire_json(shorts_path / "project.json", project_meta)
            # Etat persistant : un lot fini ne doit jamais réapparaître comme
            # « en attente » et être relancé accidentellement au démarrage.
            if all_succeeded:
                job_machine.medias_generation("Médias générés")
                job_machine.assemblage("Montage des Shorts terminé")
                job_machine.export("Exports finaux validés")
                job_machine.terminer("Lot de Shorts terminé", result=resultat)
            elif succes:
                job_machine.medias_generation("Médias générés partiellement")
                job_machine.assemblage("Montage partiellement terminé")
                job_machine.export("Exports partiellement validés")
                job_machine.partiel("Lot de Shorts partiellement terminé", result=resultat)
            else:
                job_machine.echouer(resultat.get("erreur") or "Aucun Short généré", stage="shorts")
        except Exception as persist_error:
            log(f"État des destinations Shorts non persisté : {persist_error}")
        progress_fin(erreur=resultat.get("erreur"), resultat=resultat)
        return resultat

    except Exception as e:
        resultat["erreur"] = str(e)
        try:
            if e.__class__.__name__ == "OperationCancelledError":
                job_machine.annuler("Annulation demandée par l'utilisateur")
                resultat["erreur"] = "Génération annulée par l'utilisateur. Les fichiers valides sont conservés."
        except Exception:
            pass
        progress_fin(erreur=resultat.get("erreur"), resultat=resultat)
        return resultat


def _reprendre_generation_shorts(projet_path: str, project_id: str, sujet: str = "",
                                  type_contenu: str = "priere", langue: str = "fr",
                                  duree_sec: int = 60, nb_shorts: int = 5,
                                  voix_choix: str = "3", export_destination: str = ""):
    """
    Reprend la génération Shorts APRÈS approbation du script (Phase 2: audio/video/vignette).

    Cette fonction est appelée par l'API /api/automation/shorts-script-review/{project_id}
    en arrière-plan après que l'utilisateur a validé les scripts.
    """
    from modules.automation.progress import init as progress_init
    from modules.automation.progress import etape as progress_etape
    from modules.automation.progress import terminer_etape as progress_terminer
    from modules.automation.progress import fin as progress_fin
    from modules.automation.progress import get as progress_get

    from modules.shorts.generate_shorts import (
        generer_audio_short, generer_srt_for_short, generer_thumbnail_short,
        creer_video_short, choisir_medias_short
    )
    from modules.video.gen_shotcut import generer_mlt_for_short, generer_mlt
    from modules.automation.resume_validation import audio_valid, video_valid

    config = _lire_config()
    # Conserver le même identifiant que celui créé par l'endpoint HTTP.
    if not progress_get().get("en_cours"):
        progress_init()

    resultat = {
        "ok": False, "projet": project_id, "chemin": projet_path,
        "nb_ok": 0, "nb_total": nb_shorts, "videos": [], "erreur": None
    }

    try:
        shorts_path = Path(projet_path)
        mode_visuel = "mix"
        voix_projet = str(voix_choix or "3")
        hf_voice_route = "personal_then_public"
        hf_wait_for_network = False
        publish_targets = _normaliser_destinations_publication({}, "default")
        youtube_schedule = {"videos_par_jour": 2, "heures_publication": ["08:00", "18:00"]}
        metadata = {}
        personnes_ciblees = []
        try:
            metadata = json.loads((shorts_path / "project.json").read_text(encoding="utf-8"))
            personnes_ciblees = metadata.get("personnes_ciblees") or []
            mode_visuel = metadata.get("mode_visuel", "mix")
            voix_projet = str((metadata.get("tts") or {}).get("voice_id") or voix_projet)
            hf_voice_route = str(metadata.get("tts_hf_voice_route") or hf_voice_route)
            hf_wait_for_network = bool(metadata.get("tts_hf_wait_for_network", False))
            publish_targets = _normaliser_destinations_publication(
                metadata.get("publish_targets"), metadata.get("youtube_account_id") or "default")
            youtube_schedule.update(metadata.get("youtube") or {})
        except Exception:
            pass

        # Lire les scripts depuis le dossier scripts/
        scripts_data = []
        for i in range(1, nb_shorts + 1):
            script_file = shorts_path / "scripts" / f"short_{i:02d}.txt"
            if not script_file.exists():
                log(f"  Short {i}: script introuvable — ignoré")
                continue

            script = script_file.read_text(encoding="utf-8")
            nom_safe = _slug(f"short_{i}", 30)
            audio_path = shorts_path / "audio" / f"short_{i:02d}.wav"
            video_path = shorts_path / "export" / "shorts" / f"short_{i:02d}_{nom_safe}.mp4"
            thumb_path = shorts_path / "thumbnails" / f"short_{i:02d}.png"

            # Titre depuis plan.json
            plan_file = shorts_path / "plan.json"
            titre = f"Short {i}"
            if plan_file.exists():
                try:
                    plan_data = json.loads(plan_file.read_text(encoding="utf-8"))
                    titres = plan_data.get("titres", [])
                    if i - 1 < len(titres):
                        titre = titres[i - 1]
                except Exception:
                    pass

            scripts_data.append({
                "numero": i,
                "titre": titre,
                "texte": script,
                "personne_ciblee": (personnes_ciblees[i - 1] if i - 1 < len(personnes_ciblees) else ""),
                "script_path": str(script_file),
                "audio_path": str(audio_path),
                "video_path": str(video_path),
                "thumb_path": str(thumb_path),
            })

        # Mettre à jour plan.json
        plan_file = shorts_path / "plan.json"
        if plan_file.exists():
            try:
                plan_data = json.loads(plan_file.read_text(encoding="utf-8"))
                plan_data["statut"] = "generation_phase2"
                _ecrire_json(plan_file, plan_data)
            except Exception:
                pass

        # Générer audio/video/vignette
        nb = len(scripts_data)
        succes = 0
        # Reprendre un lot sans refaire ses vidéos déjà valides ni renvoyer
        # une seconde copie sur YouTube. L'inventaire est borné aux uploads de
        # la chaîne OAuth enregistrée dans le projet.
        youtube_existing_by_title = {}
        youtube_service = None
        youtube_inventory_ok = False
        publish_slots_taken = set()
        if publish_targets.get("youtube", {}).get("enabled"):
            try:
                from modules.youtube_analyzer.youtube_upload import _get_access_token, _youtube_service
                account_id = str(publish_targets["youtube"].get("account_id") or "default")
                access_token = _get_access_token(account_id)
                if access_token:
                    youtube_service = _youtube_service(access_token)
                    channel_items = youtube_service.channels().list(
                        part="contentDetails", mine=True, maxResults=1).execute().get("items", [])
                    uploads_playlist = (channel_items[0].get("contentDetails", {})
                                        .get("relatedPlaylists", {}).get("uploads")) if channel_items else ""
                    owned_ids, page_token = [], None
                    while uploads_playlist and len(owned_ids) < 500:
                        page = youtube_service.playlistItems().list(
                            part="contentDetails", playlistId=uploads_playlist,
                            maxResults=min(50, 500 - len(owned_ids)), pageToken=page_token).execute()
                        owned_ids.extend(str(item.get("contentDetails", {}).get("videoId") or "")
                                         for item in page.get("items", [])
                                         if item.get("contentDetails", {}).get("videoId"))
                        page_token = page.get("nextPageToken")
                        if not page_token:
                            break
                    inventory = []
                    for offset in range(0, len(owned_ids), 50):
                        inventory.extend(youtube_service.videos().list(
                            part="snippet,status,statistics,contentDetails", id=",".join(owned_ids[offset:offset + 50]),
                            maxResults=50).execute().get("items", []))
                    for item in inventory:
                        title_key = str(item.get("snippet", {}).get("title") or "").strip().casefold()
                        if title_key:
                            youtube_existing_by_title.setdefault(title_key, []).append(item)
                        publish_at = str(item.get("status", {}).get("publishAt") or "")
                        if publish_at:
                            publish_slots_taken.add(publish_at[:16])
                    youtube_inventory_ok = True
            except Exception as inventory_error:
                log(f"Inventaire YouTube indisponible; reprise sans upload automatique pour éviter les doublons: {inventory_error}")

        def _prochaine_publication():
            from datetime import datetime, timedelta, timezone
            per_day = max(1, int(youtube_schedule.get("videos_par_jour") or 2))
            hours = sorted([h for h in (youtube_schedule.get("heures_publication") or []) if h]) or ["08:00", "18:00"]
            hours = hours[:per_day]
            now = datetime.now().astimezone()
            for day_offset in range(0, 120):
                for hour in sorted(hours):
                    candidate = now.replace(hour=int(hour[:2]), minute=int(hour[3:]), second=0, microsecond=0) + timedelta(days=day_offset)
                    if candidate <= now + timedelta(minutes=20):
                        continue
                    utc_value = candidate.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    key = utc_value[:16]
                    if key not in publish_slots_taken:
                        publish_slots_taken.add(key)
                        return utc_value
            raise RuntimeError("Aucun créneau de publication disponible dans les 120 prochains jours.")

        for i, sh_data in enumerate(scripts_data, 1):
            pct_debut = 0 + int(85 * (i - 1) / nb)
            pct_fin   = 0 + int(85 * i / nb)

            def _sous(frac, message, detail=""):
                progress_etape("shorts", message,
                               int(pct_debut + frac * (pct_fin - pct_debut)), detail)

            _sous(0.0, f"Short {i}/{nb} : {sh_data['titre'][:45]}", "audio (TTS)...")

            titre = sh_data["titre"]
            script = sh_data["texte"]
            script_path = Path(sh_data["script_path"])
            audio_path = Path(sh_data["audio_path"])
            video_path = Path(sh_data["video_path"])
            thumb_path = Path(sh_data["thumb_path"])

            video_deja_valide = video_valid(video_path)
            media = None
            if video_deja_valide:
                log(f"  Short {i}: vidéo locale déjà valide, rendu conservé.")
            else:
                # Audio : conserver tout fichier valide lors d'une reprise.
                _sous(0.35, f"Short {i}/{nb} : script OK — audio (TTS)...")
                try:
                    ok_audio = audio_valid(audio_path)
                    if not ok_audio:
                        ok_audio = generer_audio_short(script, str(audio_path), langue, voix_projet,
                                                       hf_voice_route=hf_voice_route,
                                                       hf_wait_for_network=hf_wait_for_network)
                except Exception as e:
                    log(f"  Short {i}: echec audio: {e}")
                    ok_audio = False
                if not ok_audio or not audio_path.exists():
                    log(f"  Short {i}: ECHEC audio — on saute")
                    continue

                _sous(0.60, f"Short {i}/{nb} : audio OK — sous-titres + image...")
                try:
                    generer_srt_for_short(str(audio_path), script, str(audio_path).replace(".wav", ".srt"))
                except Exception as e:
                    log(f"  Short {i}: srt ignore: {e}")

                visual_context = f"{titre}. {script[:420]}"
                media = choisir_medias_short(visual_context, langue, mode_visuel, shorts_path)
                if not media:
                    if mode_visuel == "hf_images":
                        raise RuntimeError(f"Short {i}: Hugging Face n'a généré aucun visuel; aucun fond répété n'a été utilisé.")
                    media = choisir_medias_short(sujet, langue, "images", shorts_path)
                if not media:
                    raise RuntimeError(f"Short {i}: aucun média local utilisable")
                _enregistrer_credits_visuels(shorts_path, metadata, media)

                _sous(0.85, f"Short {i}/{nb} : montage video (ffmpeg)...")
                try:
                    ok_video = creer_video_short(
                        str(audio_path), media, str(video_path), titre, config,
                        shorts_path=str(shorts_path), langue=langue, duree_sec=duree_sec
                    )
                except Exception as e:
                    log(f"  Short {i}: echec video: {e}")
                    ok_video = False
                if not ok_video or not video_valid(video_path):
                    log(f"  Short {i}: ECHEC video")
                    continue

            # Vignette
            _sous(0.95, f"Short {i}/{nb} : vignette...")
            try:
                if not thumb_path.exists() or thumb_path.stat().st_size < 1024:
                    generer_thumbnail_short(titre, str(thumb_path), langue=langue, type_contenu=type_contenu)
            except Exception as e:
                log(f"  Short {i}: vignette ignoree: {e}")

            # Shotcut (.mlt)
            _sous(0.98, f"Short {i}/{nb} : projet Shotcut...")
            if not video_deja_valide and media:
                try:
                    generer_mlt_for_short(str(shorts_path), i, titre, str(audio_path),
                                          media[0] if isinstance(media, list) else media, str(video_path), config)
                except Exception as e:
                    log(f"  Short {i}: projet Shotcut ignore: {e}")

            # Même destinations qu'avant la validation humaine : l'approbation
            # d'un script ne doit jamais perdre le choix de publication.
            if publish_targets["youtube"].get("enabled"):
                try:
                    from modules.youtube_analyzer.youtube_upload import upload_video
                    account_id = str(publish_targets["youtube"].get("account_id") or "default")
                    title_key = titre.strip().casefold()
                    matches = youtube_existing_by_title.get(title_key, [])
                    up = None
                    if matches:
                        # Keep a single existing target (public first, then
                        # scheduled, then strongest engagement) instead of
                        # making a duplicate during resume.
                        def _rank(item):
                            status = item.get("status", {})
                            stats = item.get("statistics", {})
                            return (status.get("privacyStatus") == "public",
                                    bool(status.get("publishAt")),
                                    int(stats.get("viewCount") or 0),
                                    int(stats.get("commentCount") or 0),
                                    int(stats.get("likeCount") or 0))
                        chosen = max(matches, key=_rank)
                        chosen_status = dict(chosen.get("status", {}))
                        publication = str(chosen_status.get("publishAt") or chosen.get("snippet", {}).get("publishedAt") or "")
                        if chosen_status.get("privacyStatus") == "private" and not chosen_status.get("publishAt"):
                            publication = _prochaine_publication()
                            chosen_status["privacyStatus"] = "private"
                            chosen_status["publishAt"] = publication
                            updated = youtube_service.videos().update(
                                part="snippet,status", body={
                                    "id": chosen["id"],
                                    "snippet": chosen.get("snippet", {}),
                                    "status": chosen_status,
                                }).execute()
                            chosen = updated
                            chosen_status = dict(updated.get("status", {}))
                        up = {"ok": True, "video_id": chosen["id"], "titre": titre,
                              "url": f"https://youtu.be/{chosen['id']}", "already_uploaded": True,
                              "publish_at": chosen_status.get("publishAt", ""),
                              "privacy_status": chosen_status.get("privacyStatus", ""),
                              "thumbnail_ok": False}
                        if thumb_path.is_file():
                            from modules.youtube_analyzer.youtube_upload import televerser_miniature
                            thumb_result = televerser_miniature(
                                chosen["id"], str(thumb_path), account_id=account_id
                            )
                            up["thumbnail_ok"] = bool(thumb_result.get("ok"))
                            up["thumbnail_error"] = str(thumb_result.get("erreur") or "")
                        else:
                            up["thumbnail_error"] = f"Miniature locale introuvable: {thumb_path}"
                        resultat.setdefault("uploads_deja_existants", []).append(up)
                        if len(matches) > 1:
                            resultat.setdefault("doublons_a_revoir", []).append({
                                "titre": titre,
                                "garder": chosen["id"],
                                "autres": [m["id"] for m in matches if m["id"] != chosen["id"]],
                            })
                    elif not youtube_inventory_ok or not youtube_service:
                        resultat.setdefault("uploads_en_attente", []).append({
                            "titre": titre, "video": str(video_path),
                            "erreur": "Inventaire YouTube indisponible; upload suspendu pour éviter une copie en double.",
                        })
                    else:
                        publication = _prochaine_publication()
                        up = upload_video(str(video_path), titre, _description_avec_credits(script, shorts_path), tags=["priere", "chretien", "foi"],
                                          publish_at=publication,
                                          chemin_thumbnail=str(thumb_path), account_id=account_id)
                        if up.get("ok"):
                            up["publish_at"] = publication
                            resultat.setdefault("uploads", []).append(up)
                            if up.get("thumbnail_ok"):
                                log(f"  Short {i}: miniature confirmée par YouTube.")
                            else:
                                log(f"  Short {i}: miniature non confirmée — {up.get('thumbnail_error') or 'raison inconnue'}")
                            youtube_existing_by_title.setdefault(title_key, []).append({
                                "id": up.get("video_id"),
                                "snippet": {"title": titre, "publishedAt": ""},
                                "status": {"privacyStatus": "private", "publishAt": publication},
                                "statistics": {"viewCount": "0", "commentCount": "0", "likeCount": "0"},
                            })
                        else:
                            resultat.setdefault("uploads_en_attente", []).append(up)

                    # Une attribution PERSONNE suit la date réelle prévue par
                    # YouTube; le worker publie la réponse le jour où la vidéo
                    # devient publique. Les tâches déjà mises en file restent
                    # dédupliquées par handle + vidéo.
                    person = sh_data.get("personne_ciblee", "")
                    if up and up.get("ok") and person:
                        from modules.youtube_analyzer.comment_reply_scheduler import enqueue_reply, generate_reply
                        target_id = str(up.get("video_id") or "")
                        if target_id:
                            reply = generate_reply(langue, titre, f"https://youtu.be/{target_id}")
                            queued = enqueue_reply(
                                account_id=account_id, target_video_id=target_id, target_title=titre,
                                not_before=str(up.get("publish_at") or publication), person_handle=person,
                                language=langue, reply_text=reply, source="edition_tag",
                            )
                            resultat.setdefault("reponses_programmees", []).append({
                                "video_id": target_id, "personne": person,
                                "job_id": queued.get("job_id", ""), "status": queued.get("status", "error"),
                                "erreur": queued.get("error", ""),
                            })
                except Exception as exc:
                    resultat.setdefault("uploads_en_attente", []).append({"titre": titre, "erreur": str(exc)})
            if publish_targets["tiktok"].get("enabled"):
                try:
                    from modules.tiktok.tiktok_platform import publish_video as publish_tiktok
                    resultat.setdefault("tiktok_uploads", []).append(publish_tiktok(
                        str(publish_targets["tiktok"].get("account_id") or ""), video_path, titre, privacy_level="SELF_ONLY"))
                except Exception as exc:
                    resultat.setdefault("tiktok_en_attente", []).append({"titre": titre, "erreur": str(exc)})
            if publish_targets["facebook"].get("enabled"):
                try:
                    from modules.facebook.facebook_platform import publish_video as publish_facebook
                    resultat.setdefault("facebook_uploads", []).append(publish_facebook(
                        str(publish_targets["facebook"].get("account_id") or ""), video_path, titre, script,
                        as_draft=True))
                except Exception as exc:
                    resultat.setdefault("facebook_en_attente", []).append({"titre": titre, "erreur": str(exc)})

            resultat["videos"].append(str(video_path))
            succes += 1
            log(f"  Short {i} OK : {video_path.name}")

        # Mettre à jour plan.json (terminé)
        if plan_file.exists():
            try:
                plan_data = json.loads(plan_file.read_text(encoding="utf-8"))
                plan_data["statut"] = "termine" if succes >= nb_shorts else "partiel"
                _ecrire_json(plan_file, plan_data)
            except Exception:
                pass

        resultat["nb_ok"] = succes
        resultat["nb_total"] = nb_shorts
        resultat["ok"] = succes > 0
        resultat["partiel"] = succes < nb_shorts
        if succes == 0:
            resultat["erreur"] = "Aucun short genere (verifie Ollama, le venv TTS et assets/images)"

        try:
            metadata["publications"] = {
                key: resultat.get(key, [])
                for key in ("uploads", "uploads_deja_existants", "uploads_en_attente", "reponses_programmees",
                            "doublons_a_revoir", "tiktok_uploads", "tiktok_en_attente", "facebook_uploads", "facebook_en_attente")
                if resultat.get(key)
            }
            metadata["statut"] = "termine" if succes >= nb_shorts else "partiel"
            metadata.setdefault("etapes", {})["video"] = "termine" if succes >= nb_shorts else "partiel"
            if _a_des_destinations(publish_targets):
                metadata.setdefault("etapes", {})["upload"] = (
                    "termine" if any(resultat.get(key) for key in ("uploads", "uploads_deja_existants", "tiktok_uploads", "facebook_uploads")) else "en_attente")
            _ecrire_json(shorts_path / "project.json", metadata)
        except Exception as persist_error:
            log(f"État des destinations Shorts reprises non persisté : {persist_error}")

        progress_fin(erreur=resultat.get("erreur"), resultat=resultat)

    except Exception as e:
        resultat["erreur"] = str(e)
        progress_fin(erreur=str(e), resultat=resultat)


def generer_video_longue_via_web(sujet, type_contenu="priere", langue="fr",
                                 duree_minutes=30, voix_choix="3",
                                 directives=None, titre=None, description=None,
                                 tags=None, intro_mode="ai_generated",
                                 intro_selected_id="", export_destination="", script_texte="", mode_visuel="mix",
                                 channel_profile_id="", auto_upload=False, duration_mode="exact", visual_style="default",
                                 publish_targets=None, hf_voice_route="personal_then_public",
                                 hf_wait_for_network=False, tts_engine=None,
                                 thumbnail_mode="auto", thumbnail_bytes=None):
    """
    Genere une VIDEO LONGUE de bout en bout (plan -> script -> audio -> images
    -> video -> vignette) de facon non interactive, avec progression.

    Cree un projet dans projects/, ecrit project.json (sujet, duree, directives,
    voix), puis enchaine : generate_script -> filter_text -> phase_video (pipeline).

    Args:
        intro_mode: "human_selected" | "ai_generated" | "none"
        intro_selected_id: ID de l'intro choisie si human_selected
        export_destination: dossier d'export personnalisé (vide = défaut)

    Returns:
        dict: {"ok": bool, "projet": str, "chemin": str, "fichier_video": str,
               "fichier_thumbnail": str, "erreur": str}
    """
    from modules.automation.progress import init as progress_init
    from modules.automation.progress import etape as progress_etape
    from modules.automation.progress import terminer_etape as progress_terminer
    from modules.automation.progress import fin as progress_fin
    from modules.automation.progress import get as progress_get
    from modules.automation.progress import set_active_job_machine

    config = _lire_config()
    hf_voice_route = hf_voice_route if hf_voice_route in {"public_then_personal", "personal_then_public", "public", "personal"} else "personal_then_public"
    progress_init()

    resultat = {
        "ok": False, "projet": "", "chemin": "", "fichier_video": "",
        "fichier_thumbnail": "", "erreur": None
    }

    try:
        from modules.tts.voix_config import get_voix_config, get_voix_label
        selected_voice = str(voix_choix or "3")
        voice_profile = get_voix_config(selected_voice)
        actual_voice_engine = str((voice_profile or {}).get("moteur") or "").lower()
        requested_voice_engine = str(tts_engine or actual_voice_engine).lower()
        if not actual_voice_engine or requested_voice_engine != actual_voice_engine:
            raise ValueError(
                f"Moteur TTS incohérent : {requested_voice_engine or 'inconnu'} demandé, "
                f"mais la voix « {get_voix_label(selected_voice)} » utilise {actual_voice_engine or 'un moteur inconnu'}. "
                "La génération a été bloquée avant la synthèse."
            )
        from services.media.nocturnal import validate_style, STYLE
        visual_style = validate_style(visual_style)
        if visual_style == STYLE:
            mode_visuel = "videos"
        duree = max(1, float(duree_minutes or 30))
        duree_demandee = duree
        texte_utilisateur = script_texte.strip()
        mots_script_utilisateur = len(re.findall(r"\b[\wÀ-ÖØ-öø-ÿ'-]+\b", texte_utilisateur)) if texte_utilisateur else 0
        channel_settings = _channel_settings(channel_profile_id)
        from core.channels.context import channel_language, channel_snapshot
        if channel_settings:
            langue = channel_language(channel_settings, langue)
        publish_targets = _normaliser_destinations_publication(
            publish_targets, channel_settings.get("youtube_account_id") or "default")
        if auto_upload and not _a_des_destinations(publish_targets):
            publish_targets["youtube"] = {
                "enabled": True,
                "account_id": str(channel_settings.get("youtube_account_id") or "default"),
            }
        if not export_destination:
            export_destination = str(channel_settings.get("output_root") or "")
        thumbnail_mode = str(thumbnail_mode or "auto").strip().lower()
        if thumbnail_mode not in {"auto", "manual"}:
            raise ValueError("Mode de miniature invalide.")
        if thumbnail_mode == "manual" and not thumbnail_bytes:
            raise ValueError("Choisis une miniature avant de lancer la vidéo.")
        # La durée demandée reste la cible du projet. Un script manuel n'est
        # jamais étiré ni modifié pour la forcer ; l'API le valide avant le
        # lancement afin d'éviter tout rendu d'une longueur inattendue.
        # Dossier projet
        projects_path = _projects_root(export_destination)
        prefix = titre or sujet
        projet_id = f"long_{_slug(prefix, 40)}_{int(time.time())}"
        projet_path = projects_path / projet_id
        projet_path.mkdir(parents=True, exist_ok=True)
        (projet_path / "chapters").mkdir(exist_ok=True)
        (projet_path / "audio").mkdir(exist_ok=True)
        (projet_path / "images").mkdir(exist_ok=True)
        (projet_path / "export").mkdir(exist_ok=True)
        manual_thumbnail_path = (
            _sauver_miniature_utilisateur(projet_path, thumbnail_bytes)
            if thumbnail_mode == "manual" else None
        )
        resultat["projet"] = projet_id
        resultat["chemin"] = str(projet_path)

        type_map = {
            "1": "priere", "2": "storytelling", "3": "storytelling", "4": "general",
            "5": "priere", "6": "storytelling", "7": "general",
            "priere": "priere", "storytelling": "storytelling", "general": "general",
            "kids_story": "kids_story",
            "priere_ht": "priere", "storytelling_ht": "storytelling", "general_ht": "general",
            "storytelling_en": "storytelling", "fun_facts": "fun_facts", "educational": "educational",
            "documentary": "documentary", "fun_facts_en": "fun_facts", "educational_en": "educational",
            "documentary_en": "documentary", "fun_facts_ht": "fun_facts",
            "educational_ht": "educational", "documentary_ht": "documentary"
        }
        type_contenu = normalize_content_type(type_map.get(str(type_contenu), type_contenu))
        content_profile = resolve_content_profile(type_contenu)

        # project.json avec directives + duree + voix + intro_mode + export_destination
        project_data = stamp_project_profile({
            "id": projet_id,
            "sujet": sujet,
            # Le titre saisi dans l'édition est la référence unique pour la
            # vidéo, la miniature et l'upload : ne pas laisser la vignette
            # inventer un autre titre.
            "titre_video": str(titre or sujet).strip(),
            "type_contenu": type_contenu,
            "content_profile": content_profile,
            "channel_profile_id": str(channel_profile_id or ""),
            "channel_name": str(channel_settings.get("name") or ""),
            "channel_snapshot": channel_snapshot(channel_settings),
            "youtube_account_id": str(publish_targets["youtube"].get("account_id") or channel_settings.get("youtube_account_id") or "default"),
            "langue": langue,
            "duree_cible_minutes": duree,
            "duree_demandee_minutes": duree_demandee,
            "youtube_channel_id": str(channel_settings.get("youtube_channel_id") or ""),
            "duration_mode": "exact" if duration_mode == "exact" else "natural",
            "visual_style": visual_style,
            "directives": directives or None,
            "script_source": "utilisateur" if script_texte.strip() else "ia",
            "tts_voix": selected_voice,
            "tts_engine": requested_voice_engine,
            "tts": {
                "voice_id": selected_voice,
                "label": get_voix_label(selected_voice),
                "engine": requested_voice_engine,
                "voice_key": str((voice_profile or {}).get("voix") or ""),
                "strict": True,
                "fallback": "xtts" if requested_voice_engine == "huggingface" else "",
            },
            "tts_hf_voice_route": hf_voice_route,
            "tts_hf_wait_for_network": bool(hf_wait_for_network),
            "thumbnail_mode": thumbnail_mode,
            "thumbnail_source": "user" if manual_thumbnail_path else "studio_ai",
            "thumbnail_file": manual_thumbnail_path.relative_to(projet_path).as_posix() if manual_thumbnail_path else "",
            "mode_visuel": mode_visuel if mode_visuel in ("images", "videos", "mix", "hf_images", "local_images") else "mix",
            "intro_mode": intro_mode if intro_mode in ("human_selected", "ai_generated", "none") else "ai_generated",
            "intro_selected_id": intro_selected_id if intro_mode == "human_selected" else "",
            "export_destination": str(projects_path),
            "youtube": {"auto_upload": bool(publish_targets["youtube"].get("enabled")), "privacy_status": "private"},
            "publish_targets": publish_targets,
            "meta": {
                "profil": content_profile,
                "genere_le": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "automatique": False,
                "duree_cible": duree,
                "duree_demandee": duree_demandee,
                "mots_cles": tags or [],
                "touche_humaine": bool((config.get("human_touch") or {}).get("actif", False))
            },
            "etapes": {
                "script": "en_attente", "chapitres": "en_attente",
                "audio": "en_attente", "musique_fond": "en_attente",
                "images": "en_attente", "video": "en_attente",
                "thumbnail": "en_attente", "upload": "en_attente"
            }
        })
        (projet_path / "project.json").write_text(
            json.dumps(project_data, ensure_ascii=False, indent=2), encoding="utf-8")

        # Le job est créé avant le plan/LLM : le bouton Arrêter est donc valide
        # dès le début, pas uniquement pendant le montage vidéo.
        from modules.automation.job_state import JobStateMachine
        from modules.automation.cancellation import get_cancellation_token
        active_job_id = str(progress_get().get("job_id") or "")
        job_machine = JobStateMachine(projet_id, "long_video", active_job_id, project_dir=projet_path)
        job_machine.demarrer("Préparation du projet")
        set_active_job_machine(job_machine)
        get_cancellation_token(job_machine.job_id, create=True)

        def verifier_annulation():
            token = get_cancellation_token(job_machine.job_id, create=False)
            if token:
                token.throw_if_cancelled()

        # 1. Script : l'utilisateur peut fournir son texte, sans appel LLM.
        # Il est découpé en chapitres pour préserver TTS/reprise/montage.
        _sys_argv = sys.argv
        verifier_annulation()
        if texte_utilisateur:
            # Une introduction humaine remplace le titre et le préambule oral
            # d'un script collé. La première section structurée marque alors
            # le véritable début du contenu. Si le texte commence déjà par la
            # prière et n'a pas de section, il reste inchangé.
            if intro_mode == "human_selected":
                section = re.search(
                    r"(?im)^\s*(?:PARTIE|CHAPITRE)\s*(?:1|I|UN)\b[^\r\n]*[\r\n]+",
                    texte_utilisateur,
                )
                if section:
                    texte_utilisateur = texte_utilisateur[section.end():].lstrip()
                    log("Intro humaine choisie : titre et préambule du script personnel retirés")
            mots = re.findall(r"\b[\wÀ-ÖØ-öø-ÿ'-]+\b", texte_utilisateur)
            if len(mots) < 20:
                raise ValueError("Le script personnel est trop court (20 mots minimum).")
            if langue == "fr" and re.search(r"(?i)\b(the|and|with|your|you|lord|god|healing)\b", texte_utilisateur):
                raise ValueError("Le script annoncé en français contient de l'anglais. Corrige-le avant le TTS.")
            phrases = re.split(r"(?<=[.!?…])\s+", texte_utilisateur)
            nombre = max(1, min(25, round(duree / 5)))
            taille = max(1, (len(phrases) + nombre - 1) // nombre)
            chapitres = [" ".join(phrases[i:i + taille]).strip() for i in range(0, len(phrases), taille)]
            chapitres = [c for c in chapitres if c]
            progress_etape("script", "Import du script personnel...", 8, f"{len(mots)} mots — durée estimée {len(mots)/130:.1f} min")
            for index, chapitre in enumerate(chapitres, 1):
                (projet_path / "chapters" / f"ch{index:02d}.txt").write_text(chapitre, encoding="utf-8")
            (projet_path / "script.txt").write_text(texte_utilisateur, encoding="utf-8")
            _ecrire_json(projet_path / "plan.json", {"chapitres": [f"Chapitre {i}" for i in range(1, len(chapitres)+1)]})
            project_data["chapitres"] = [
                {"id": f"ch{i:02d}", "texte": c,
                 "script_file": f"chapters/ch{i:02d}.txt",
                 "audio_file": f"audio/ch{i:02d}.wav"}
                for i, c in enumerate(chapitres, 1)
            ]
            project_data["meta"]["duree_estimee_minutes"] = round(len(mots) / 130, 1)
            project_data["etapes"]["script"] = "termine"
            project_data["etapes"]["chapitres"] = "termine"
            _ecrire_json(projet_path / "project.json", project_data)
            progress_terminer("script", "termine", "Script personnel importé")
        else:
            progress_etape("script", "Generation du script (plan + chapitres)...", 8)
            from modules.brain.generate_script import main as generate_main
            sys.argv = ["generate_script.py", str(projet_path)]
            try:
                generate_main()
            finally:
                sys.argv = _sys_argv
            try:
                from modules.content.humanizer_guard import report as humanizer_report
                script_file = projet_path / "script.txt"
                if script_file.is_file():
                    project_data["humanizer"] = humanizer_report(
                        script_file.read_text(encoding="utf-8"), langue, type_contenu)
                    _ecrire_json(projet_path / "project.json", project_data)
            except Exception as humanizer_error:
                log(f"Rapport Humanizer vidéo longue ignoré : {humanizer_error}")
            verifier_annulation()
            progress_terminer("script", "termine", "Script genere")

        # 2. Filtre (interdits directives + nettoyage)
        progress_etape("chapitres", "Filtrage du texte...", 18)
        verifier_annulation()
        if not texte_utilisateur:
            from modules.brain.filter_text import main as filter_main
            sys.argv = ["filter_text.py", str(projet_path)]
            try:
                filter_main()
            finally:
                sys.argv = _sys_argv
        progress_terminer("chapitres", "termine", "Texte filtre")

        # 3. Phase video (audio + musique + images + montage + vignette)
        #    On force la voix choisie dans la config pour cette generation.
        from modules.automation.pipeline import PipelineAutomation
        pipeline = PipelineAutomation()
        pipeline.config["tts_voix"] = str(voix_choix)
        pipeline.resultat["projet_creer"] = projet_id
        pipeline.phase_video(projet_id, project_path=projet_path)

        resultat["fichier_video"] = pipeline.resultat.get("fichier_video", "")
        resultat["fichier_thumbnail"] = pipeline.resultat.get("fichier_thumbnail", "")
        resultat["ok"] = bool(resultat["fichier_video"])
        if not resultat["ok"]:
            phase_video = (pipeline.resultat.get("phases") or {}).get("video") or {}
            resultat["erreur"] = (
                pipeline.resultat.get("erreur")
                or phase_video.get("message")
                or "Vidéo non produite : consulte les détails de la phase vidéo du projet."
            )
            # Ne pas afficher 95 % ni générer le projet Shotcut après un échec
            # TTS qui a empêché le montage. La barre doit se terminer sur la
            # vraie étape fautive et afficher son message exploitable.
            progress_terminer("audio", "echec", resultat["erreur"])
            progress_fin(erreur=resultat["erreur"], resultat=resultat)
            return resultat

        # 4. Projet Shotcut (.mlt portable) — BONUS : echec non bloquant
        #    Meme pattern que generer_shorts_via_web (bonus step)
        progress_etape("thumbnail", "Generation projet Shotcut...", 95)
        try:
            generer_mlt(str(projet_path), auto=True)
            log(f"Projet Shotcut genere pour {projet_id}")
        except Exception as e:
            log(f"Projet Shotcut ignore: {e}")

        # 5. Publication facultative vers les destinations choisies. Un échec
        # OAuth/réseau ne remet jamais en cause le rendu local valide.
        if resultat["ok"] and _a_des_destinations(publish_targets):
            progress_etape("upload", "Préparation des envois…", 96)
            publication_results = {}
            upload_data = {"ok": False, "erreur": "YouTube non sélectionné"}
            try:
                from services.media.credits import append_credits_to_description, write_project_credits

                video_path = str(resultat["fichier_video"])
                thumbnail_path = str(resultat.get("fichier_thumbnail") or "")
                write_project_credits(projet_path)
                texte_description = description or sujet
                texte_description = append_credits_to_description(texte_description, projet_path)
                if publish_targets["youtube"].get("enabled"):
                    from modules.youtube_analyzer.youtube_upload import upload_video
                    upload_data = upload_video(
                        chemin_video=video_path, titre=titre or sujet,
                        description=texte_description, tags=list(tags or []),
                        privacy_status="private",
                        chemin_thumbnail=thumbnail_path if Path(thumbnail_path).is_file() else None,
                        account_id=str(publish_targets["youtube"].get("account_id") or "default"),
                    )
                    publication_results["youtube"] = upload_data
                    log("Upload YouTube terminé" if upload_data.get("ok") else f"Upload YouTube en attente : {upload_data.get('erreur', '?')}")
                if publish_targets["tiktok"].get("enabled"):
                    from modules.tiktok.tiktok_platform import publish_video as publish_tiktok
                    try:
                        publication_results["tiktok"] = publish_tiktok(
                            str(publish_targets["tiktok"].get("account_id") or ""),
                            video_path, titre or sujet, privacy_level="SELF_ONLY")
                    except Exception as exc:
                        publication_results["tiktok"] = {"ok": False, "erreur": f"{type(exc).__name__}: {exc}"}
                if publish_targets["facebook"].get("enabled"):
                    from modules.facebook.facebook_platform import publish_video as publish_facebook
                    try:
                        publication_results["facebook"] = publish_facebook(
                            str(publish_targets["facebook"].get("account_id") or ""),
                            video_path, titre or sujet, texte_description, as_draft=True)
                    except Exception as exc:
                        publication_results["facebook"] = {"ok": False, "erreur": f"{type(exc).__name__}: {exc}"}
                successful = [name for name, item in publication_results.items() if item.get("ok") or item.get("video_id") or item.get("publish_id")]
                progress_terminer("upload", "termine" if successful else "en_attente",
                                  "Envoi terminé : " + (", ".join(successful) if successful else "à reprendre"))
            except Exception as exc:
                upload_data = {"ok": False, "erreur": f"{type(exc).__name__}: {exc}"}
                publication_results["system"] = upload_data
                progress_terminer("upload", "en_attente", "Upload YouTube en attente")
                log(f"Upload YouTube en attente : {upload_data['erreur']}")

            resultat["upload"] = upload_data
            resultat["publications"] = publication_results
            try:
                project_data = json.loads((projet_path / "project.json").read_text(encoding="utf-8"))
                project_data.setdefault("etapes", {})["upload"] = "termine" if any(
                    item.get("ok") or item.get("video_id") or item.get("publish_id")
                    for item in publication_results.values()) else "en_attente"
                project_data.setdefault("youtube", {}).update({
                    "auto_upload": bool(publish_targets["youtube"].get("enabled")),
                    "privacy_status": "private",
                    "upload": upload_data,
                })
                project_data["publish_targets"] = publish_targets
                project_data["publications"] = publication_results
                _ecrire_json(projet_path / "project.json", project_data)
            except Exception as exc:
                # L'export et l'upload ont déjà été traités ; une anomalie de
                # journalisation ne doit pas signaler une fausse panne vidéo.
                log(f"État upload non persisté : {exc}")

        progress_fin(erreur=resultat.get("erreur"), resultat=resultat)
        return resultat

    except Exception as e:
        resultat["erreur"] = str(e)
        try:
            if e.__class__.__name__ == "OperationCancelledError":
                job_machine.annuler("Annulation demandée par l'utilisateur")
                resultat["erreur"] = "Génération annulée par l'utilisateur. Les fichiers valides sont conservés."
        except Exception:
            pass
        progress_fin(erreur=resultat.get("erreur"), resultat=resultat)
        return resultat


def lister_projets_longues():
    """Liste les projets de videos longues generes depuis /edition."""
    config = _lire_config()
    projects_path = _projects_root()
    if not projects_path.exists():
        return []

    projets = []
    for p in sorted(projects_path.glob("long_*"), reverse=True):
        if not p.is_dir():
            continue
        pj = p / "project.json"
        data = {}
        if pj.exists():
            try:
                data = json.loads(pj.read_text(encoding="utf-8"))
            except Exception:
                pass

        # Check job state for failed/interrupted/recoverable projects
        job_state_file = p / ".job_state.json"
        job_state = {}
        if job_state_file.exists():
            try:
                job_state = json.loads(job_state_file.read_text(encoding="utf-8-sig"))
            except Exception:
                pass

        videos = sorted((p / "export" / "video").glob("*.mp4")) if (p / "export" / "video").exists() else []
        thumbs = sorted((p / "thumbnail").glob("*.png")) if (p / "thumbnail").exists() else []
        etapes = data.get("etapes", {})

        # Determine status: prefer project.json etapes, but fallback to job state
        # Also detect stuck/incomplete projects from project.json steps
        statut_video = etapes.get("video")
        if not statut_video or statut_video == "?":
            # Fallback to job state
            job_state_val = job_state.get("state", "")
            if job_state_val in ("FAILED", "ECHEC"):
                statut_video = "erreur"
            elif job_state_val in ("INTERRUPTED", "INTERROMPU"):
                statut_video = "interrompu"
            elif job_state_val in ("RECOVERABLE", "RECUPERABLE"):
                statut_video = "recuperable"
            elif job_state_val in ("PARTIAL", "PARTIEL"):
                statut_video = "partiel"
            elif job_state_val in ("WAITING_FOR_SCRIPT_REVIEW", "EN_ATTENTE_REVUE_SCRIPT"):
                statut_video = "attente_revue"
            elif job_state_val in ("GENERATING", "EN_GENERATION"):
                statut_video = "en_cours"
            elif job_state_val in ("COMPLETED", "TERMINE"):
                statut_video = "termine"
            else:
                statut_video = job_state_val.lower() if job_state_val else "?"
        else:
            # Project.json has video status, but check if project is stuck in earlier steps
            # e.g., script=en_cours but video=en_attente means it's in progress or stuck
            script_status = etapes.get("script", "")
            chapitres_status = etapes.get("chapitres", "")
            audio_status = etapes.get("audio", "")
            if script_status == "en_cours" and statut_video == "en_attente":
                # Script generation started but not finished, video not started
                # This is a stuck/incomplete project
                if job_state:
                    # Use job state if available
                    job_state_val = job_state.get("state", "")
                    if job_state_val in ("FAILED", "ECHEC"):
                        statut_video = "erreur"
                    elif job_state_val in ("INTERRUPTED", "INTERROMPU"):
                        statut_video = "interrompu"
                    elif job_state_val in ("RECOVERABLE", "RECUPERABLE"):
                        statut_video = "recuperable"
                    elif job_state_val in ("PARTIAL", "PARTIEL"):
                        statut_video = "partiel"
                    elif job_state_val in ("WAITING_FOR_SCRIPT_REVIEW", "EN_ATTENTE_REVUE_SCRIPT"):
                        statut_video = "attente_revue"
                    elif job_state_val in ("GENERATING", "EN_GENERATION"):
                        statut_video = "en_cours"
                    else:
                        statut_video = "en_cours"  # default for stuck projects
                else:
                    # No job state, but script is en_cours and video en_attente = stuck
                    statut_video = "en_cours"
            elif script_status == "termine" and chapitres_status == "termine" and audio_status == "termine" and statut_video == "en_attente":
                # Script done, audio done, but video not started = waiting or stuck
                if job_state:
                    job_state_val = job_state.get("state", "")
                    if job_state_val:
                        if job_state_val in ("FAILED", "ECHEC"):
                            statut_video = "erreur"
                        elif job_state_val in ("INTERRUPTED", "INTERROMPU"):
                            statut_video = "interrompu"
                        elif job_state_val in ("RECOVERABLE", "RECUPERABLE"):
                            statut_video = "recuperable"
                        elif job_state_val in ("PARTIAL", "PARTIEL"):
                            statut_video = "partiel"
                        elif job_state_val in ("WAITING_FOR_SCRIPT_REVIEW", "EN_ATTENTE_REVUE_SCRIPT"):
                            statut_video = "attente_revue"
                        elif job_state_val in ("GENERATING", "EN_GENERATION"):
                            statut_video = "en_cours"
                        elif job_state_val in ("COMPLETED", "TERMINE"):
                            statut_video = "termine"
                        else:
                            statut_video = job_state_val.lower()
                    else:
                        statut_video = "attente"  # ready for video generation
                else:
                    statut_video = "attente"

        projets.append({
            "nom": p.name,
            "sujet": data.get("sujet", ""),
            "langue": data.get("langue", "fr"),
            "type": data.get("type_contenu", ""),
            "duree_minutes": data.get("duree_cible_minutes", ""),
            "duration_report": data.get("duration_report", {}),
            "statut": statut_video,
            "video": str(videos[-1]) if videos else "",
            "thumbnail": str(thumbs[-1]) if thumbs else ""
        })
    return projets


def lister_projets_shorts():
    """Liste les projets shorts existants + videos generees."""
    projects_path = _projects_root()
    if not projects_path.exists():
        return []

    projets = []
    for p in sorted(projects_path.glob("shorts_*"), reverse=True):
        if not p.is_dir():
            continue
        plan = {}
        pj = p / "plan.json"
        if pj.exists():
            try:
                plan = json.loads(pj.read_text(encoding="utf-8"))
            except Exception:
                pass

        # Check job state for failed/interrupted/recoverable projects
        job_state_file = p / ".job_state.json"
        job_state = {}
        if job_state_file.exists():
            try:
                job_state = json.loads(job_state_file.read_text(encoding="utf-8-sig"))
            except Exception:
                pass

        videos = [str(v) for v in sorted((p / "export" / "shorts").glob("*.mp4"))] if (p / "export" / "shorts").exists() else []

        # Determine status: prefer plan.json, but fallback to job state
        # Also handle orphaned projects (no plan.json) that have videos
        if plan:
            statut = plan.get("statut", "?")
            if not statut or statut == "?":
                job_state_val = job_state.get("state", "")
                if job_state_val in ("FAILED", "ECHEC"):
                    statut = "erreur"
                elif job_state_val in ("INTERRUPTED", "INTERROMPU"):
                    statut = "interrompu"
                elif job_state_val in ("RECOVERABLE", "RECUPERABLE"):
                    statut = "recuperable"
                elif job_state_val in ("PARTIAL", "PARTIEL"):
                    statut = "partiel"
                elif job_state_val in ("WAITING_FOR_SCRIPT_REVIEW", "EN_ATTENTE_REVUE_SCRIPT"):
                    statut = "attente_revue"
                elif job_state_val in ("GENERATING", "EN_GENERATION"):
                    statut = "en_cours"
                elif job_state_val in ("COMPLETED", "TERMINE"):
                    statut = "termine"
                else:
                    statut = job_state_val.lower() if job_state_val else "?"
        else:
            # Orphaned project (no plan.json) - determine status from videos
            if videos:
                statut = "termine"  # has videos = completed
            elif job_state:
                job_state_val = job_state.get("state", "")
                if job_state_val in ("FAILED", "ECHEC"):
                    statut = "erreur"
                elif job_state_val in ("INTERRUPTED", "INTERROMPU"):
                    statut = "interrompu"
                elif job_state_val in ("RECOVERABLE", "RECUPERABLE"):
                    statut = "recuperable"
                elif job_state_val in ("PARTIAL", "PARTIEL"):
                    statut = "partiel"
                elif job_state_val in ("WAITING_FOR_SCRIPT_REVIEW", "EN_ATTENTE_REVUE_SCRIPT"):
                    statut = "attente_revue"
                elif job_state_val in ("GENERATING", "EN_GENERATION"):
                    statut = "en_cours"
                elif job_state_val in ("COMPLETED", "TERMINE"):
                    statut = "termine"
                else:
                    statut = job_state_val.lower() if job_state_val else "?"
            else:
                statut = "inconnu"

        projets.append({
            "nom": p.name,
            "sujet": plan.get("sujet", ""),
            "langue": plan.get("langue", "fr"),
            "type": plan.get("type_contenu", ""),
            "nb_shorts": plan.get("nb_shorts", 0),
            "nb_videos": len(videos),
            "statut": statut,
            "videos": videos[:10]
        })
    return projets


# ---------------------------------------------------------------
# VIGNETTES (thumbnails) standalone
# ---------------------------------------------------------------

def generer_thumbnail_via_web(titre, output_path=None, projet_nom="", content_type="long_video", template_key=""):
    """
    Genere une vignette standalone a partir d'un titre via le generateur UNIFIE.

    Args:
        titre: titre a afficher
        output_path: chemin cible optionnel (sinon projet temporaire)
        projet_nom: nom du projet (si existant) pour stocker dans le bon dossier
        content_type: "short" (9:16) | "long_video" (16:9) — OBLIGATOIRE explicite
        template_key: modèle PhotoCraft facultatif

    Returns:
        dict: {"ok": bool, "chemin": str, "message": str}
    """
    try:
        from modules.thumbnail.unified_thumbnail import creer_thumbnail
        from pathlib import Path
        import tempfile
        import shutil

        # Determiner le dossier projet
        if projet_nom:
            project_path = paths.PROJECTS_DIR / projet_nom
        elif output_path:
            project_path = Path(output_path).parent
            if project_path.name == "thumbnails":
                project_path = project_path.parent
        else:
            # Projet temporaire
            d = paths.PROJECTS_DIR / "thumbnails_web"
            d.mkdir(parents=True, exist_ok=True)
            project_path = d / f"thumb_{_slug(titre, 30)}"

        project_path.mkdir(parents=True, exist_ok=True)

        data = {
            "sujet": titre,
            "titre_video": titre,
            "langue": "fr",
            "type_contenu": "general",
            "thumbnail_template": template_key,
        }

        res = creer_thumbnail(project_path, data, content_type=content_type, style_key="14")

        # Si output_path fourni, copier le PNG unifie vers cet emplacement
        if output_path and res.get("png") and Path(res["png"]).exists():
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(str(res["png"]), str(output_path))
            return {"ok": True, "chemin": output_path, "project_id": project_path.name,
                    "photocraft_svg": str((res.get("photocraft_project") or {}).get("svg") or ""),
                    "message": "Vignette generee"}

        if res.get("png") and Path(res["png"]).exists():
            return {"ok": True, "chemin": str(res["png"]), "project_id": project_path.name,
                    "photocraft_svg": str((res.get("photocraft_project") or {}).get("svg") or ""),
                    "message": "Vignette generee"}

        return {"ok": False, "message": "Echec generation vignette"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


# ---------------------------------------------------------------
# CLONAGE DE VOIX
# ---------------------------------------------------------------

def cloner_voix_via_web(nom, chemin_audio, description=""):
    """Prépare une référence de voix XTTS depuis un fichier audio."""
    try:
        from modules.tts.voice_cloner import cloner_voix
        voix = cloner_voix(nom, chemin_audio, description)
        if voix:
            return {"ok": True, "voix": voix, "message": f"Voix '{nom}' clonee"}
        return {"ok": False, "message": "Clonage impossible : la référence audio n'a pas pu être préparée."}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def lister_voix_clonees_via_web():
    try:
        from modules.tts.voice_cloner import lister_voix_clonees
        return lister_voix_clonees()
    except Exception as e:
        return []
