# -*- coding: utf-8 -*-
"""
pipeline.py — Pipeline d'automatisation

Analyse -> Decide -> Produit -> Upload
Orchestre la creation de contenu de bout en bout.

NOUVEAU : Intégration JobStateMachine + ErrorLog + UnifiedConfig
- États persistants via .job_state.json
- Checkpoint WAITING_FOR_SCRIPT_REVIEW
- Export destination custom
- Reprise auto au restart
- Error logging structuré
"""

import json
import sys
import os
from pathlib import Path
from datetime import datetime
from modules.utils.filenames import nom_fichier_sur

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(_rac))
    from core import paths


def _detecter_contextes_projet(projet_nom):
    """
    Détecte les contextes d'un projet depuis project.json.
    Retourne une liste de contextes valides.
    """
    CONTEXTES_AUTORISES = [
        "MORNING", "EVENING", "SLEEP", "ANXIETY", "PROTECTION",
        "GRATITUDE", "HEALING", "FAMILY", "HOPE", "FAITH", "TRIAL"
    ]
    try:
        pjson = paths.PROJECTS_DIR / projet_nom / "project.json"
        if pjson.exists():
            data = json.loads(pjson.read_text(encoding="utf-8"))
            contextes = data.get("intro_context", [])
            if isinstance(contextes, list):
                return [c for c in contextes if c in CONTEXTES_AUTORISES]
    except Exception:
        pass
    # Par défaut : MORNING
    return ["MORNING"]

from modules.automation.content_planner import (
    suggerer_contenu,
    analyser_tendances_youtube,
    analyser_performances_profil
)
from modules.automation.progress import (
    init as progress_init,
    etape as progress_etape,
    terminer_etape as progress_terminer,
    attendre_humaine as progress_attente,
    reprendre as progress_reprendre,
    fin as progress_fin,
    get as progress_get,
    get_active_job_machine,
    set_active_job_machine,
    set_job_state,
    set_export_destination,
    set_intro_mode,
    charger_jobs_recuperables,
    reprendre_job,
    configure_step_weights,
    DEFAULT_STEP_WEIGHTS,
)
from modules.automation.error_log import log_error, log_warning, log_job_error
from modules.automation.preflight import run_preflight
from modules.automation.job_state import atomic_write_json
from modules.config.unified_config import get_config, resolve_export_destination
from modules.video.build_video import get_duree_audio
from core.profiles.content_profiles import (
    normalize_content_type,
    resolve_content_profile,
    stamp_project_profile,
)


def log(msg, job_id: str = None):
    """Log avec préfixe job_id pour traçabilité structurée."""
    if job_id:
        print(f"[JOB:{job_id}] [PIPELINE] {msg}")
    else:
        print(f"[PIPELINE] {msg}")


def _lire_config():
    # Resolution via core/paths : en mode installe, la config UTILISATEUR
    # (%USERPROFILE%\StudioIA\config.json) prime sur la config embarque.
    try:
        from core import paths
        return paths.lire_config()
    except Exception:
        try:
            config_path = Path(__file__).parent.parent.parent / "config.json"
            with open(config_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}


def automation_tts_voice_id(engine: str, language: str = "fr", config: dict | None = None,
                            requested_voice_id: str | None = None) -> str:
    """Select a stable automation voice ID for Hugging Face or local XTTS."""
    config = config if isinstance(config, dict) else (_lire_config() or {})
    engine = str(engine or "huggingface").strip().lower()
    language = str(language or "fr").strip().lower()
    from modules.tts.voix_config import VOIX_DISPONIBLES, CLONED_VOICES, get_voix_config
    tts_cfg = config.get("tts") or {}
    requested = str(requested_voice_id or "").strip()
    if requested:
        profile = get_voix_config(requested)
        requested_engine = str(profile.get("moteur") or "").lower()
        if engine == "xtts" and requested_engine == "xtts":
            clone = next((v for v in CLONED_VOICES if str(v.get("key")) == requested), None)
            clone_language = str((clone or {}).get("language") or "").lower()
            if not (clone_language and language.startswith("en") and not clone_language.startswith("en")):
                return requested
        if engine == "huggingface" and requested_engine == "huggingface":
            requested_language = str(profile.get("language") or "").lower()
            if ((language.startswith("en") and requested_language.startswith("english"))
                    or (not language.startswith("en") and requested_language.startswith("french"))):
                return requested
    if engine == "xtts":
        candidates = [str(tts_cfg.get("hf_xtts_fallback_voice") or ""), str(config.get("tts_voix") or "")]
        for voice_id in candidates:
            if voice_id and get_voix_config(voice_id).get("moteur") == "xtts":
                return voice_id
        return "2"
    preferred = "25" if language.startswith("en") else "23"
    configured = str(config.get("tts_voix") or "")
    profile = VOIX_DISPONIBLES.get(configured) or {}
    profile_language = str(profile.get("language") or "").lower()
    if (profile.get("moteur") == "huggingface"
            and ((language.startswith("en") and profile_language.startswith("english"))
                 or (not language.startswith("en") and profile_language.startswith("french")))):
        return configured
    return preferred


class PipelineAutomation:
    """
    Pipeline complet de creation de contenu automatisee.

    Utilisation:
        pipeline = PipelineAutomation(profil_id="prayer")
        resultat = pipeline.executer()
    """

    def __init__(self, profil_id="prayer", mode_silencieux=False, directives=None,
                 skip_script_review=False, mode_visuel=None, channel_profile_id="",
                 publish_targets=None, target_duration_minutes=None,
                 duration_mode=None, tts_engine=None, hf_wait_for_network=False,
                 tts_voice_id=None):
        self.profil_id = profil_id
        self.mode_silencieux = mode_silencieux
        self.directives = directives
        self.skip_script_review = bool(skip_script_review)
        self.mode_visuel = mode_visuel if mode_visuel in {"images", "videos", "mix", "intelligent", "hf_images", "local_images"} else None
        self.target_duration_minutes = (
            max(1.0, min(float(target_duration_minutes), 180.0))
            if target_duration_minutes is not None else None
        )
        self.duration_mode = duration_mode if duration_mode in {"exact", "natural"} else None
        self.config = _lire_config()
        # Automation exposes a simple engine choice while keeping the actual
        # voice IDs compatible with existing project/TTS configuration.
        self.tts_engine = str(tts_engine or "huggingface").lower()
        self.tts_voice_id = str(tts_voice_id or "").strip()
        self.hf_wait_for_network = bool(hf_wait_for_network)
        if self.tts_engine not in {"huggingface", "xtts"}:
            self.tts_engine = "huggingface"
        if self.tts_engine == "huggingface":
            self.config.setdefault("tts", {})["hf_xtts_fallback_enabled"] = True
            self.config.setdefault("tts", {})["hf_wait_for_network"] = self.hf_wait_for_network
        # Résolution unique au lancement. Ce contexte est ensuite inscrit dans
        # le projet, au lieu de relire le compte global actif avant l'upload.
        from core.channels.context import active_channel, channel_content_type, channel_language, publication_targets
        self.channel_settings = active_channel(channel_profile_id)
        self.channel_profile_id = str(self.channel_settings.get("id") or "")
        self.channel_language = channel_language(self.channel_settings, "fr")
        self.channel_content_type = channel_content_type(self.channel_settings, "general")
        self.publish_targets = publication_targets(
            publish_targets, self.channel_settings, default_youtube=True)
        self.youtube_account_id = str(
            self.publish_targets["youtube"].get("account_id")
            or self.channel_settings.get("youtube_account_id") or "default"
        )
        self.resultat = {
            "timestamp": datetime.now().isoformat(),
            "profil": profil_id,
            "phases": {},
            "succes": False,
            "erreur": None,
            "suggestion": None,
            "projet_creer": None
        }

    def phase_analyse(self):
        """Phase 1: Analyser l'etat du systeme et les opportunites"""
        log("Phase 1: Analyse...")
        progress_etape("analyse", "Analyse du systeme (diagnostic, tendances, performances)...", -1)

        # Diagnostic systeme
        try:
            from modules.diagnostic import executer_diagnostic
            diagnostic = executer_diagnostic(silent=True)
            self.resultat["phases"]["diagnostic"] = {
                "score": diagnostic.get("score_pct", 0),
                "services": {k: v.get("ok", False) if isinstance(v, dict) else False
                            for k, v in diagnostic.get("etapes", {}).items()
                            if isinstance(v, dict) and "ok" in v}
            }
        except Exception as e:
            self.resultat["phases"]["diagnostic"] = {"erreur": str(e)}

        # Performances du profil
        try:
            perf = analyser_performances_profil(self.profil_id)
            self.resultat["phases"]["performances"] = perf
        except Exception as e:
            self.resultat["phases"]["performances"] = {"erreur": str(e)}

        # Tendances YouTube
        try:
            tendances = analyser_tendances_youtube(self.channel_settings.get("youtube_channel_id") or None)
            if tendances:
                self.resultat["phases"]["tendances"] = {
                    "ok": True,
                    "videos_populaires": [
                        {"titre": v.get("titre", "?"), "vues": v.get("vues", 0)}
                        for v in (tendances.get("videos", [])[:5])
                    ]
                }
            else:
                self.resultat["phases"]["tendances"] = {
                    "ok": False,
                    "raison": "YouTube API non configure"
                }
        except Exception as e:
            self.resultat["phases"]["tendances"] = {"ok": False, "erreur": str(e)}

        progress_terminer("analyse", "termine", "Analyse terminee")
        log(f"  Analyse terminee. Score: {self.resultat['phases'].get('diagnostic', {}).get('score', '?')}%")
        return self

    def phase_decision(self):
        """Phase 2: Decider quoi produire"""
        log("Phase 2: Decision...")
        progress_etape("decision", "Decision du contenu a produire...", -1)

        tendances = self.resultat.get("phases", {}).get("tendances", {})
        suggestion = suggerer_contenu(
            profil_id=self.profil_id,
            tendances=tendances if tendances.get("ok") else None,
            channel_settings=self.channel_settings,
        )

        self.resultat["suggestion"] = suggestion
        self.resultat["phases"]["decision"] = {
            "sujet": suggestion.get("titre", ""),
            "type": suggestion.get("type", "generic"),
            "raison": suggestion.get("raison", "")
        }

        progress_terminer("decision", "termine", "Contenu decide")
        log(f"  Contenu suggere: {suggestion.get('titre', '?')[:60]}")
        return self

    def phase_production(self, force_generer=False):
        """
        Phase 3: Produire le contenu

        Args:
            force_generer: Si True, lance la generation meme sans confirmation
        """
        log("Phase 3: Production...")

        if not force_generer:
            log("  Mode preview — aucune generation lancee")
            self.resultat["phases"]["production"] = {
                "statut": "preview",
                "message": "Mode preview. Passe force_generer=True pour lancer la production."
            }
            return self

        suggestion = self.resultat.get("suggestion", {})
        if not suggestion:
            self.resultat["phases"]["production"] = {
                "statut": "erreur",
                "message": "Aucune suggestion disponible. Lance d'abord la phase decision."
            }
            return self

        # Directives de l'utilisateur (citer, interdire, commentateurs) injectees
        # dans la suggestion -> portees par _creer_projet dans project.json
        if self.directives:
            suggestion["directives"] = self.directives

        # Creer le projet
        progress_etape("production", "Creation du projet...", -1)
        projet_nom = self._creer_projet(suggestion)
        self.resultat["projet_creer"] = projet_nom

        if not projet_nom:
            self.resultat["phases"]["production"] = {
                "statut": "erreur",
                "message": "Impossible de creer le projet"
            }
            return self

        # Initialiser JobStateMachine pour ce projet
        job_machine = get_active_job_machine()
        if not job_machine:
            from modules.automation.job_state import JobStateMachine
            job_machine = JobStateMachine(projet_nom, "long_video")
        self._job_machine = job_machine
        # Enregistrer le JSM dans progress.py pour que project_id soit disponible dans /api/automation/progress
        set_active_job_machine(job_machine)

        # Récupérer job_id pour logging structuré
        job_id = job_machine.job_id

        # Charger config unifiée
        unified_cfg = get_config()

        # Sécurité : initialiser intro_mode AVANT tout try/except pour éviter NameError
        # (ex: reprise sur vieux projet sans champ, ou exception précoce)
        intro_mode = "none"

        # Déterminer intro_mode depuis config + suggestion + project.json
        ht_config = self.config.get("human_touch", {})
        intro_mode = ht_config.get("mode", "ai_generated")  # "human_selected" | "ai_generated" | "none"
        if not ht_config.get("actif", False):
            intro_mode = "none"

        # Lire project.json pour voir si intro_mode déjà défini (reprise)
        try:
            pjson = paths.PROJECTS_DIR / projet_nom / "project.json"
            if pjson.exists():
                data = json.loads(pjson.read_text(encoding="utf-8"))
                if "intro_mode" in data:
                    intro_mode = data["intro_mode"]
        except Exception:
            pass

        # Sauvegarder intro_mode dans JobStateMachine et project.json
        job_machine.set_intro_mode(intro_mode)
        set_intro_mode(intro_mode)
        self._save_intro_mode_to_project(projet_nom, intro_mode)

        # Export destination custom
        export_dest = suggestion.get("export_destination", "")
        if export_dest:
            job_machine.set_export_destination(export_dest)
            set_export_destination(export_dest)

        # JobState: début génération
        job_machine.commencer_generation("Génération du contenu...")

        # === TOUCHE HUMAINE ===
        try:
            from modules.human_touch.intro_voice import generer_intro, sauvegarder_texte_intro, get_intro_projet
            from modules.human_touch.intro_library import get_intro_by_id
            if ht_config.get("actif", False):
                sujet = suggestion.get("description", suggestion.get("titre", ""))

                if intro_mode == "human_selected":
                    # MODE HUMAN_SELECTED : récupérer intro existante depuis la librairie
                    intro_id = suggestion.get("intro_selected_id", "")
                    if intro_id:
                        intro = get_intro_by_id(intro_id)  # chercher par ID dans la librairie
                        if intro:
                            texte = intro.get("transcription", "")
                            self.resultat["intro"] = {
                                "statut": "pret",
                                "projet": projet_nom,
                                "texte": texte,
                                "mode": "human_selected",
                                "intro_id": intro_id,
                                "message": f"Intro sélectionnée: {intro.get('nom', intro_id)}"
                            }
                            log(f"  Intro human_selected récupérée: {intro_id} — {intro.get('nom', '')}")
                            job_machine.terminer_etape("intro", "termine", "Intro humaine sélectionnée")
                        else:
                            log(f"  Intro {intro_id} introuvable dans la librairie, fallback mode ai_generated")
                            intro_mode = "ai_generated"
                    else:
                        log("  human_selected mais pas d'intro_selected_id, fallback ai_generated")
                        intro_mode = "ai_generated"

                if intro_mode == "ai_generated":
                    # MODE AI_GENERATED : générer texte + attendre enregistrement
                    intro = generer_intro(
                        sujet=sujet,
                        profil_id=self.profil_id,
                        duree_secondes=ht_config.get("duree_intro_secondes", 30),
                        projet_nom=projet_nom
                    )
                    if intro.get("ok"):
                        texte = intro.get("texte", "")
                        try:
                            projet_dir = paths.PROJECTS_DIR / projet_nom
                            (projet_dir / "intro_texte.txt").write_text(texte, encoding="utf-8")
                        except Exception as e:
                            log(f"  Intro: ecriture texte projet impossible: {e}")
                        sauvegarder_texte_intro(projet_nom, texte)
                        self.resultat["intro"] = {
                            "statut": "en_attente_enregistrement",
                            "projet": projet_nom,
                            "texte": texte,
                            "mode": "ai_generated",
                            "message": "Enregistre ta voix dans la page /human-touch pour l'ajouter en debut de video."
                        }
                        log(f"  Intro générée pour {projet_nom} — en attente d'enregistrement")

                        # PAUSE TOUCHE HUMAINE
                        job_machine.transitionner(
                            __import__("modules.automation.job_state", fromlist=["JobState"]).JobState.EN_ATTENTE_REVUE_SCRIPT,
                            "Enregistre ta voix dans la page /human-touch, puis c'est automatique.",
                            pct=28, stage="intro"
                        )
                        progress_attente(
                            "Enregistre ta voix dans la page /human-touch, puis c'est automatique.",
                            28
                        )
                        enregistrement = self._attendre_enregistrement_intro(
                            projet_nom,
                            timeout=int(ht_config.get("attente_max_minutes", 60)) * 60
                        )
                        if enregistrement.get("ok"):
                            audio_path = enregistrement.get("audio", "")
                            texte_intro = enregistrement.get("texte", "")
                            intro_id = enregistrement.get("intro_id", "")
                            fichier = enregistrement.get("fichier", "")

                            # Sauvegarder dans la bibliothèque avec status EDITED (en attente d'approbation)
                            if audio_path and texte_intro:
                                try:
                                    from modules.human_touch.intro_library import creer_intro, changer_status, lier_intro_au_projet
                                    # Créer l'intro dans la bibliothèque
                                    lib_intro_id = creer_intro(
                                        nom=f"Intro {projet_nom} - {datetime.now().strftime('%d/%m/%Y')}",
                                        contextes=self._detecter_contextes_projet(projet_nom),
                                        audio_path=audio_path,
                                        transcription=texte_intro,
                                        description=f"Intro générée par IA et enregistrée pour le projet {projet_nom}",
                                        type_intro="ai_generated",
                                        voice="user",
                                        duree_secondes=ht_config.get("duree_intro_secondes", 30)
                                    )
                                    # Lier au projet
                                    lier_intro_au_projet(lib_intro_id, projet_nom)
                                    # Status EDITED = enregistrée mais pas encore approuvée par l'utilisateur
                                    changer_status(lib_intro_id, "EDITED")
                                    log(f"  Intro sauvegardée dans la bibliothèque: {lib_intro_id} (status EDITED)")
                                    self.resultat["intro"]["intro_id"] = lib_intro_id
                                    self.resultat["intro"]["status"] = "EDITED"
                                except Exception as e:
                                    log(f"  Erreur sauvegarde bibliothèque: {e}")

                            progress_reprendre("Intro enregistree — poursuite automatique du pipeline.", 32)
                            self.resultat["intro"]["statut"] = "enregistre"
                            self.resultat["intro"]["message"] = "Intro enregistree et integree automatiquement."
                            log(f"  Intro enregistree pour {projet_nom} — poursuite automatique")
                            job_machine.terminer_etape("intro", "termine", "Intro humaine enregistrée")
                        else:
                            log("  Aucune intro enregistrée — poursuite sans intro")
                            self.resultat["intro"]["statut"] = "aucune"
                            self.resultat["intro"]["message"] = "Delai d'attente depasse — video sans intro."
                            job_machine.terminer_etape("intro", "termine", "Pas d'intro (timeout)")
                    else:
                        self.resultat["intro"] = {"statut": "erreur", "erreur": intro.get("message", "?")}
                        log_job_error(job_machine, "intro", f"Échec génération intro: {intro.get('message')}", error_code="INTRO_GEN_FAILED")

                elif intro_mode == "none":
                    # MODE NONE : pas d'intro
                    self.resultat["intro"] = {
                        "statut": "aucune",
                        "projet": projet_nom,
                        "texte": "",
                        "mode": "none",
                        "message": "Pas d'intro — la vidéo commence directement par la prière."
                    }
                    log(f"  Mode none: pas d'intro pour {projet_nom}")
                    job_machine.terminer_etape("intro", "termine", "Pas d'intro (mode none)")

        except Exception as e:
            log(f"  Erreur generation intro: {e}")
            log_job_error(job_machine, "intro", f"Exception: {e}", exception=e, error_code="INTRO_EXCEPTION")

        # === GÉNÉRATION SCRIPT ===
        try:
            log(f"  Generation du script pour {projet_nom}...", job_id)
            job_machine.transitionner(
                __import__("modules.automation.job_state", fromlist=["JobState"]).JobState.SCRIPT_PRET,
                "Génération du script (plan + chapitres)...", pct=30, stage="script"
            )
            progress_etape("script", "Generation du script (plan + chapitres)...", -1)

            projet_path = str(paths.PROJECTS_DIR / projet_nom)

            from modules.brain.generate_script import main as generate_main
            import sys as _sys
            old_argv = _sys.argv
            # Pass job_id as 2nd argument for structured logging
            _sys.argv = ["generate_script.py", projet_path, job_id]
            try:
                generate_main()
            finally:
                _sys.argv = old_argv

            # Filtrer avec filter_text.main()
            from modules.brain.filter_text import main as filter_main
            _sys.argv = ["filter_text.py", projet_path]
            try:
                filter_main()
            finally:
                _sys.argv = old_argv

            log(f"  Script genere pour: {projet_nom}", job_id)
            job_machine.terminer_etape("script", "termine", "Script généré et filtré")

            # Export pour revue script (checkpoint) — sauvegarde structurée des chapitres
            try:
                from modules.brain.script_review import exporter_chapitres_pour_revue
                projet_path = str(paths.PROJECTS_DIR / projet_nom)
                exporter_chapitres_pour_revue(projet_path)
                log("  Export revue script effectué")
            except Exception as e:
                log(f"  Export revue script échoué: {e}")

            # === CHECKPOINT REVUE SCRIPT (optionnel) ===
            if unified_cfg.pipeline.script_review_enabled and not self.skip_script_review:
                job_machine.transitionner(
                    __import__("modules.automation.job_state", fromlist=["JobState"]).JobState.EN_ATTENTE_REVUE_SCRIPT,
                    "Script prêt — en attente de validation utilisateur", pct=30, stage="script_review"
                )
                progress_attente(
                    "Script généré — ouvre l'onglet Edition pour revoir les chapitres puis valide.",
                    30
                )
                # Le pipeline s'arrête ici jusqu'à validation via API /api/automation/script-review
                # La reprise se fera via phase_video appelée après approbation
                self.resultat["phases"]["production"] = {
                    "statut": "en_attente_revue_script",
                    "projet": projet_nom,
                    "message": "Script prêt — en attente de validation"
                }
                return self

        except Exception as e:
            log(f"  Erreur generation script: {e}")
            import traceback
            traceback.print_exc()
            log_job_error(job_machine, "script", f"Exception: {e}", exception=e, error_code="SCRIPT_GEN_FAILED")
            job_machine.echouer(str(e), stage="script", exception=type(e).__name__, recoverable=True)
            # Ne pas poursuivre sur TTS, montage ou upload avec un script
            # absent. L'appelant affichera l'erreur détaillée et Atelier pourra
            # reprendre ce même projet une fois le réseau revenu.
            raise RuntimeError(f"Génération du script échouée : {e}") from e

        self.resultat["phases"]["production"] = {
            "statut": "termine",
            "projet": projet_nom
        }
        progress_terminer("production", "termine", f"Production terminee — projet {projet_nom}")

        return self

    def _save_intro_mode_to_project(self, projet_nom: str, intro_mode: str):
        """Sauvegarde intro_mode dans project.json."""
        try:
            pjson = paths.PROJECTS_DIR / projet_nom / "project.json"
            if pjson.exists():
                data = json.loads(pjson.read_text(encoding="utf-8"))
                data["intro_mode"] = intro_mode
                atomic_write_json(pjson, data)
        except Exception as e:
            log(f"  Impossible de sauvegarder intro_mode: {e}")

    def phase_video(self, projet_nom, project_path=None):
        """
        Phase 3.5 : Genere le contenu video du projet
        (audio TTS -> musique de fond -> images -> montage video -> vignette).

        Meme sequence que le GUI PowerShell (app_gui._run_pipeline),
        appelee de facon NON interactive. Chaque sous-etape est
        tolerante aux erreurs (log + continue) pour que le pipeline
        aille au bout.

        NOUVEAU : Intégration JobStateMachine + ErrorLog + UnifiedConfig
        - Transitions d'état persistées
        - Export destination custom
        - Checkpoint reprise
        """
        import shutil
        import sys as _sys

        log(f"Phase Video: {projet_nom}")
        projet_path = Path(project_path) if project_path else (paths.PROJECTS_DIR / projet_nom)
        pjson = projet_path / "project.json"

        # Récupérer JobStateMachine
        job_machine = getattr(self, "_job_machine", None)
        if not job_machine:
            from modules.automation.job_state import JobStateMachine
            job_machine = JobStateMachine(projet_nom, "long_video", project_dir=projet_path)
            self._job_machine = job_machine
        # Identifiant stable pour chaque log de la phase vidéo. Une ancienne
        # branche ComposIA utilisait cette variable sans l'initialiser et
        # pouvait donc arrêter un projet après avoir produit sa musique.
        job_id = job_machine.job_id
        # La page Edition et l'annulation doivent voir exactement le même job.
        set_active_job_machine(job_machine)
        try:
            from modules.automation.cancellation import get_cancellation_token
            get_cancellation_token(job_machine.job_id, create=True)
        except Exception:
            pass

        unified_cfg = get_config()

        # Sécurité : initialiser intro_mode AVANT tout try/except pour éviter NameError
        # (ex: reprise sur vieux projet sans champ, ou exception précoce)
        intro_mode = "none"

        # Lire intro_mode et export_destination depuis project.json
        try:
            data = json.loads(pjson.read_text(encoding="utf-8"))
        except Exception as e:
            log(f"  Impossible de lire project.json: {e}")
            data = {}

        intro_mode = data.get("intro_mode", "none")
        export_dest = data.get("export_destination", "")
        if export_dest:
            job_machine.set_export_destination(export_dest)

        # JobState: début phase video (après script approuvé)
        if job_machine.state.value in ("SCRIPT_PRET", "SCRIPT_APPROUVE", "EN_ATTENTE_REVUE_SCRIPT"):
            job_machine.script_approuve("Script validé — démarrage phase vidéo")

        # --- 1. Audio TTS ---
        job_machine.voix_generation("Génération audio TTS (chapitres)...")
        progress_etape("audio", "Generation audio TTS (chapitres)...", -1)
        missing_audio = []
        try:
            from modules.tts.run_tts import main as tts_main
            # La voix choisie dans l'interface appartient au projet et doit
            # survivre à une reprise ; la config globale n'est qu'un secours.
            voix = str(data.get("tts_voix") or self.config.get("tts_voix") or "3")
            requested_engine = str((data.get("tts") or {}).get("engine") or data.get("tts_engine") or "").lower()
            if requested_engine:
                from modules.tts.voix_config import get_voix_config, get_voix_label
                actual_engine = str((get_voix_config(voix) or {}).get("moteur") or "").lower()
                if actual_engine != requested_engine:
                    raise RuntimeError(
                        f"Moteur TTS incohérent : le projet demande {requested_engine}, "
                        f"mais la voix « {get_voix_label(voix)} » est associée à {actual_engine or 'aucun moteur'}. "
                        "Audio non généré afin d’éviter un changement silencieux de voix."
                    )
            old_argv = _sys.argv
            # Pass job_id as 3rd argument for structured logging
            data["tts_hf_voice_route"] = str(data.get("tts_hf_voice_route") or "personal_then_public")
            _sys.argv = ["run_tts.py", str(projet_path), voix, job_machine.job_id]
            try:
                tts_main()
            finally:
                _sys.argv = old_argv
            # Une seule piste valide ne suffit pas : sinon le montage démarre
            # sur un projet partiel et échoue plus loin avec un message vidéo
            # trompeur. Chaque chapitre doit posséder un WAV réellement lisible.
            chapters = data.get("chapitres") or []
            audio_ok = bool(chapters)
            missing_audio = []
            try:
                from modules.automation.resume_validation import audio_valid
                for chapter in chapters:
                    chapter_id = str(chapter.get("id") or "")
                    audio_file = str(chapter.get("audio_file") or f"audio/{chapter_id}.wav")
                    audio_path = projet_path / audio_file
                    if not audio_valid(audio_path):
                        missing_audio.append(chapter_id or audio_file)
                audio_ok = not missing_audio
            except Exception as exc:
                audio_ok = False
                missing_audio = [f"validation audio: {exc}"]
            if audio_ok:
                log(f"  Audio: OK — {len(chapters)}/{len(chapters)} chapitres valides", job_machine.job_id)
            else:
                log(f"  Audio incomplet — manquants/invalides: {', '.join(missing_audio[:8])}", job_machine.job_id)
        except Exception as e:
            import traceback
            traceback.print_exc()
            log(f"  Erreur generation audio: {e}")
            audio_ok = False
            log_job_error(job_machine, "audio", f"TTS échoué: {e}", exception=e, error_code="TTS_FAILED", recoverable=True)

        if not audio_ok:
            audio_error = (
                "Audio TTS incomplet — chapitres sans audio valide : "
                + (", ".join(missing_audio[:12]) if missing_audio else "validation audio échouée")
                + ". Les audios et morceaux déjà générés sont conservés; le projet peut être repris."
            )
            self.resultat["phases"]["video"] = {
                "statut": "erreur",
                "message": audio_error
            }
            log("  Audio TTS echoue — abandon de la phase video")
            self.resultat["erreur"] = audio_error
            job_machine.echouer(audio_error, stage="audio", recoverable=True)
            return self

        job_machine.terminer_etape("audio", "termine", "Audio TTS généré")
        progress_terminer("audio", "termine", "Audio TTS genere")

        # --- 2. Musique de fond ---
        job_machine.medias_generation("Génération musique de fond...")
        progress_etape("musique_fond", "Musique de fond...", -1)
        musique_copier = None
        # Une reprise conserve une musique déjà générée et lisible. Cela évite
        # de refaire un appel ComposIA et garantit l'idempotence de l'étape.
        try:
            from modules.audio.music_selection import musique_valide
            musique_existante = projet_path / "audio" / "musique_fond.mp3"
            if musique_existante.exists() and musique_valide(musique_existante):
                musique_copier = musique_existante
                log("  Musique de fond existante validée et réutilisée", job_id)
        except Exception as e:
            log(f"  Validation de la musique existante impossible: {e}", job_id)
        # Une musique ComposIA est unique au projet. Si le moteur local ne peut
        # pas répondre, le repli reste local, vérifié et évite les répétitions.
        try:
            from modules.audio.composia import generer_musique_fond, preparer_audio_pour_video, check_fluidsynth
            from modules.audio.music_selection import musique_valide
            if not musique_copier and check_fluidsynth():
                type_contenu = data.get("type_contenu", "generic")
                sujet = data.get("sujet", "")
                prompt = (
                    f"Musique instrumentale originale, très douce, lente et sans paroles pour {type_contenu}. "
                    f"Sujet: {sujet}. Piano feutré, cordes legato et pads aériens, tempo ralenti, "
                    "réverbération chaleureuse, notes non piquées, volume discret, sans batterie, "
                    "sans percussion, cymbales, tambour, claquement ni rythme de batterie."
                )
                result = generer_musique_fond(str(projet_path), prompt, nom="musique_fond")
                if result.get("succes") and result.get("mp3") and musique_valide(Path(result["mp3"])):
                    preparer_audio_pour_video(str(projet_path), result["mp3"])
                    musique_copier = projet_path / "audio" / "musique_fond.mp3"
                    log("  Musique originale générée par ComposIA", job_id)
        except Exception as e:
            log(f"  ComposIA indisponible, repli local: {e}", job_id)
        if not musique_copier:
            try:
                from modules.audio.music_selection import copier_musique_locale
                musique_copier = copier_musique_locale(projet_path)
                if musique_copier:
                    log(f"  Musique locale sélectionnée: {Path(musique_copier).name}", job_id)
                else:
                    raise RuntimeError("aucune musique locale audio valide")
            except Exception as e:
                log(f"  Musique: copie impossible: {e}")
                log_job_error(job_machine, "musique_fond", f"Copie musique échouée: {e}", exception=e, error_code="MUSIC_COPY_FAILED")
        job_machine.terminer_etape("musique_fond", "termine", "Musique de fond prête")
        progress_terminer("musique_fond", "termine", "Musique de fond prete")

        # --- 3. Images ---
        job_machine.medias_generation("Téléchargement/génération images...")
        progress_etape("images", "Telechargement images...", -1)
        # Une reprise ne doit pas rappeler l'IA/Pexels lorsque les fonds déjà
        # enregistrés dans project.json sont réellement lisibles. Outre le
        # temps perdu, cela pouvait immobiliser un montage récupérable sur un
        # appel Ollama de génération de mots-clés.
        images_existantes_valides = False
        try:
            from modules.images.library_manager import image_valide
            data_existante = json.loads(pjson.read_text(encoding="utf-8"))
            fonds_existants = data_existante.get("images_data", {}).get("backgrounds", [])
            images_existantes_valides = bool(fonds_existants) and all(
                image_valide(projet_path / str(fond.get("fichier", "")))
                for fond in fonds_existants
            )
        except Exception:
            images_existantes_valides = False
        try:
            if images_existantes_valides:
                log(f"  Images: {len(fonds_existants)} fonds valides réutilisés", job_machine.job_id)
            else:
                from modules.images.library_manager import main as img_main
                old_argv = _sys.argv
                # Pass job_id as 2nd argument for structured logging
                _sys.argv = ["library_manager.py", str(projet_path), job_machine.job_id]
                try:
                    img_main()
                finally:
                    _sys.argv = old_argv
        except Exception as e:
            log(f"  Images: library_manager erreur: {e}", job_machine.job_id)
            log_job_error(job_machine, "images", f"Library manager échoué: {e}", exception=e, error_code="IMAGES_FAILED", recoverable=True)

        # Verifier que des fonds existent ; sinon fallback assets/backgrounds
        images_ok = False
        try:
            data = json.loads(pjson.read_text(encoding="utf-8"))
            images_ok = bool(data.get("images_data", {}).get("backgrounds"))
        except Exception:
            pass

        if not images_ok:
            log("  Images: fallback vers assets/backgrounds")
            try:
                bg_src = Path(__file__).parent.parent.parent / "assets" / "backgrounds"
                bg_dest = projet_path / "images" / "backgrounds"
                bg_dest.mkdir(parents=True, exist_ok=True)
                fonds = sorted(list(bg_src.glob("*.jpg")) + list(bg_src.glob("*.png")))[:5]
                bgs = []
                for i, f in enumerate(fonds, 1):
                    nom = f"bg_fallback_{i:02d}.jpg"
                    shutil.copy(str(f), str(bg_dest / nom))
                    bgs.append({"fichier": f"images/backgrounds/{nom}", "mot_cle": "fallback", "nom": nom})
                if bgs:
                    data["images_data"] = {"backgrounds": bgs, "overlays": []}
                    atomic_write_json(pjson, data)
                    images_ok = True
                    log(f"  Images fallback: {len(bgs)} fonds copies")
            except Exception as e:
                log(f"  Images fallback erreur: {e}")
                log_job_error(job_machine, "images", f"Fallback images échoué: {e}", exception=e, error_code="IMAGES_FALLBACK_FAILED")
        else:
            log(f"  Images: {len(data.get('images_data', {}).get('backgrounds', []))} fonds OK")

        if not images_ok:
            log("  Aucune image — on continue (build_video ignorera les segments sans fond)")
        job_machine.terminer_etape("images", "termine" if images_ok else "echec",
                          f"{len(data.get('images_data', {}).get('backgrounds', []))} fonds"
                          if images_ok else "aucun fond")
        progress_terminer("images", "termine" if images_ok else "echec",
                          f"{len(data.get('images_data', {}).get('backgrounds', []))} fonds"
                          if images_ok else "aucun fond")

        # --- 3.5. Analyse sémantique du script pour appariement visuel ---
        # (NOUVEAU : module script_analysis.py pour comprendre le contenu
        #  et mapper images/vidéos de fond de façon cohérente)
        job_machine.medias_generation("Analyse sémantique du script...")
        progress_etape("script_analysis", "Analyse sémantique pour appariement visuel...", -1)
        try:
            from modules.brain.script_analysis import analyser_et_mapper
            data = json.loads(pjson.read_text(encoding="utf-8"))
            images_data = data.get("images_data", {})
            langue = data.get("langue", "fr")

            # Récupérer les vidéos disponibles si mode vidéo activé
            videos_data = None
            unified_cfg = get_config()
            # Le choix du projet prime sur la préférence globale. Cela garantit
            # qu'une reprise conserve exactement le mode images/vidéos/mix
            # sélectionné lors de la création.
            mode_visuel = data.get("mode_visuel") or (
                unified_cfg.video.mode_visuel if hasattr(unified_cfg.video, 'mode_visuel') else "images"
            )
            if mode_visuel in ("videos", "mix", "intelligent"):
                try:
                    from services.media.media_library import MediaLibrary
                    from modules.brain.script_analysis import extraire_entites, _visual_query
                    lib = MediaLibrary(unified_cfg.to_dict() if hasattr(unified_cfg, 'to_dict') else {})
                    # Préparer des recherches visuelles par scène avant le
                    # téléchargement : un garçon qui court doit déclencher une
                    # requête vidéo correspondante, pas un fond générique.
                    scene_queries = []
                    if data.get("type_contenu") in {"storytelling", "documentary", "fun_facts", "educational"}:
                        for chapter in data.get("chapitres", []):
                            script_file = projet_path / str(chapter.get("script_file") or "")
                            try:
                                scene_text = script_file.read_text(encoding="utf-8-sig") if script_file.exists() else ""
                            except OSError:
                                scene_text = ""
                            if scene_text:
                                query = _visual_query(extraire_entites(scene_text, langue), scene_text, langue)
                                if query and query != "cinematic natural scene" and query not in scene_queries:
                                    scene_queries.append(query)
                    duree_totale = sum(
                        get_duree_audio(str(projet_path / "audio" / f"{ch['id']}.wav"))
                        for ch in data.get("chapitres", [])
                        if (projet_path / "audio" / f"{ch['id']}.wav").exists()
                    ) or 3600
                    medias_info = lib.preparer_medias_pour_projet(
                        sujet=data.get("sujet", "Vidéo"),
                        duree_secondes=duree_totale,
                        mode_visuel=mode_visuel,
                        langue=langue,
                        projet_id=data.get("id", "projet"),
                        visual_queries=scene_queries[:5],
                        visual_style=data.get("visual_style", "default"),
                    )
                    videos_data = medias_info.get("videos", [])
                    log(f"  {len(videos_data)} vidéos disponibles pour mapping sémantique")
                except Exception as e:
                    log(f"  Préparation médias vidéo échouée (continuera sans): {e}")

            # Lancer l'analyse sémantique
            analyse_resultat = analyser_et_mapper(
                project_path=str(projet_path),
                langue=langue,
                images_data=images_data,
                videos_data=videos_data
            )
            nb_mapped = len(analyse_resultat.get("mapping_medias", {}))
            log(f"  Analyse sémantique: {nb_mapped} chapitres mappés sur {len(data.get('chapitres', []))}")
            job_machine.terminer_etape("script_analysis", "termine", f"{nb_mapped} chapitres mappés")
            progress_terminer("script_analysis", "termine", f"{nb_mapped} chapitres mappés")
        except ImportError:
            log("  Module script_analysis non disponible (optionnel) — mapping classique utilisé")
            job_machine.terminer_etape("script_analysis", "ignore", "module absent")
            progress_terminer("script_analysis", "ignore", "module absent")
        except Exception as e:
            log(f"  Erreur analyse sémantique (non bloquant): {e}")
            log_job_error(job_machine, "script_analysis", f"Analyse sémantique échouée: {e}", exception=e, error_code="SCRIPT_ANALYSIS_FAILED", recoverable=True)
            job_machine.terminer_etape("script_analysis", "echec", str(e))
            progress_terminer("script_analysis", "echec", str(e))

        # --- 4. Montage video ---
        job_machine.assemblage("Montage vidéo (Ken Burns, particules, sous-titres, intro humaine)...")
        progress_etape("video", "Montage video (lent ~7 min)...", -1)
        video_brute = projet_path / "temp_video" / "video_brute.mp4"
        video_recuperee = False
        montage_failed = False
        try:
            # Si la fusion a réussi mais que le mixage/export a échoué, ne
            # refaisons pas 20 minutes de segments.  Nous reprenons seulement
            # le mixage final (si une musique est disponible), jamais une copie
            # muette/voix-seule qui masquerait une musique attendue.
            from modules.video.media_validator import MediaValidator
            brute_ok, brute_msg = MediaValidator().quick_check(str(video_brute)) if video_brute.exists() else (False, "absente")
            # Une piste audio/vidéo présente ne suffit pas : une ancienne fusion
            # par copie de flux pouvait raccourcir très fortement les PTS.
            # Ne promouvons le rendu brut que si sa durée correspond aux WAV.
            if (data.get("duration_mode") == "exact" or data.get("intro_mode") == "human_selected"
                    or data.get("visual_style") == "prayer_nocturnal"):
                # Recovery must pass through the same intro/timing finalizer.
                brute_ok = False
            if brute_ok:
                audios = list((projet_path / "audio").glob("ch*.wav"))
                expected_duration = sum(get_duree_audio(str(audio)) for audio in audios)
                raw_duration = get_duree_audio(str(video_brute))
                if expected_duration and abs(raw_duration - expected_duration) / expected_duration > 0.02:
                    brute_ok = False
                    brute_msg = (f"durée incohérente ({raw_duration:.0f}s au lieu de "
                                 f"{expected_duration:.0f}s)")
                    log(f"  Rendu brut rejeté : {brute_msg}", job_id)
            if brute_ok:
                nom_lisible = nom_fichier_sur(data.get("nom_lisible") or data.get("sujet") or "video")
                final_video = projet_path / "export" / "video" / f"{nom_lisible}_final.mp4"
                final_video.parent.mkdir(parents=True, exist_ok=True)
                from modules.video.build_video import ajouter_musique, choisir_musique
                music_file = choisir_musique(str(paths.MUSIC_DIR), projet_path)
                config_audio = data.get("config", {}) if isinstance(data.get("config"), dict) else {}
                if music_file:
                    log("  Rendu brut valide : reprise du mixage musique uniquement...", job_id)
                    mix_ok = ajouter_musique(
                        str(video_brute), music_file, str(final_video),
                        config_audio.get("music_volume", 0.10),
                        config_audio.get("voice_volume", 1.0),
                        config_audio.get("reverb_level", 0.3),
                        config_audio.get("delay_level", 0.2),
                        config_audio.get("eq_preset", "normal"), job_id=job_id,
                        config=config_audio,
                    )
                    if not mix_ok:
                        raise RuntimeError("mixage final impossible depuis le rendu brut")
                    data["mixage_musique"] = True
                else:
                    shutil.copy2(video_brute, final_video)
                    data["mixage_musique"] = False
                data["etapes"]["video"] = "termine"
                data["fichier_final"] = f"export/video/{final_video.name}"
                from modules.automation.resume_validation import _atomic_json
                _atomic_json(pjson, data)
                video_recuperee = True
                log(f"  Rendu brut validé et exporté sans nouveau montage: {final_video.name}", job_id)
        except Exception as e:
            log(f"  Récupération du rendu brut impossible: {e}", job_id)

        if not video_recuperee:
            try:
                from modules.video.build_video import main as bv_main
                old_argv = _sys.argv
                # argv: style=7 (aleatoire), particules=5 (aleatoire), kenburns=8 (aleatoire), logo=""
                _sys.argv = ["build_video.py", str(projet_path), "7", "5", "8", "", "-j", job_id]
                try:
                    bv_main()
                finally:
                    _sys.argv = old_argv
            except BaseException as e:
                montage_failed = True
                # CORRIGE 08/08 : BaseException (pas seulement Exception) pour que
                # SystemExit provenant de build_video ne tue pas le thread sans
                # jamais appeler progress_fin (job fige a 75% pour toujours).
                import traceback
                traceback.print_exc()
                log(f"  Erreur montage video: {e}")
                log_job_error(job_machine, "video", f"Montage vidéo échoué: {e}", exception=e, error_code="VIDEO_BUILD_FAILED", recoverable=True)
                # La cause exacte doit survivre au thread et être lisible dans
                # le projet ; l'interface ne doit pas se limiter à « vidéo non
                # produite » lorsque FFmpeg donne une raison exploitable.
                try:
                    from modules.automation.resume_validation import _atomic_json
                    current = json.loads(pjson.read_text(encoding="utf-8"))
                    current["video_error"] = {
                        "stage": "montage_video",
                        "type": type(e).__name__,
                        "message": str(e),
                        "recorded_at": datetime.now().isoformat(),
                        "recoverable": True,
                    }
                    _atomic_json(pjson, current)
                except Exception as persist_error:
                    log(f"  Impossible d'enregistrer l'erreur vidéo: {persist_error}", job_id)

        # --- 5. Vignette ---
        job_machine.medias_generation("Génération vignette...")
        manual_thumbnail = str(data.get("thumbnail_mode") or "").lower() == "manual"
        thumbnail_requested_manual = manual_thumbnail
        manual_path = None
        if manual_thumbnail:
            progress_etape("thumbnail", "Vérification de la miniature fournie...", -1)
            manual_rel = str(data.get("thumbnail_file") or "")
            manual_path = (projet_path / manual_rel).resolve() if manual_rel else None
            if manual_path and projet_path.resolve() in manual_path.parents and manual_path.is_file() and manual_path.stat().st_size > 1024:
                log(f"  Miniature fournie conservée : {manual_path.name}; génération automatique ignorée.")
            else:
                manual_thumbnail = False
                log("  Miniature choisie introuvable ou invalide; la vidéo ne sera pas envoyée avec une autre image sans accord.")
                log_warning("thumbnail", "La miniature manuelle est absente ou invalide.",
                            project_id=projet_nom, job_id=job_id,
                            context={"error_code": "MANUAL_THUMBNAIL_MISSING"})
        else:
            progress_etape("thumbnail", "Generation vignette...", -1)
            try:
                from modules.thumbnail.thumbnail_builder import main as th_main
                old_argv = _sys.argv
                _sys.argv = ["thumbnail_builder.py", str(projet_path), "14"]
                try:
                    th_main()
                finally:
                    _sys.argv = old_argv
            except Exception as e:
                log(f"  Erreur vignette: {e}")
                log_job_error(job_machine, "thumbnail", f"Vignette échouée: {e}", exception=e, error_code="THUMBNAIL_FAILED", recoverable=True)

        thumb_status = "termine" if (not thumbnail_requested_manual or (manual_path and manual_path.is_file())) else "echec"
        thumb_message = "Miniature fournie conservée" if thumbnail_requested_manual else "Vignette générée"
        job_machine.terminer_etape("thumbnail", thumb_status, thumb_message)
        progress_terminer("thumbnail", thumb_status, thumb_message)

        # --- Export final avec destination custom ---
        job_machine.export("Export final...")
        progress_etape("export", "Export final...", -1)

        # Résoudre destination export
        final_export_dir = resolve_export_destination(projet_nom, export_dest)
        # Note: build_video écrit dans projet/export/video/ ; on copie si custom
        # (build_video gère déjà fichier_final dans project.json)

        # Si export_dest custom, copier la vidéo finale là-bas
        if export_dest and self.resultat.get("fichier_video"):
            try:
                import shutil
                src_video = Path(self.resultat["fichier_video"])
                if src_video.exists():
                    final_export_dir.mkdir(parents=True, exist_ok=True)
                    dest_video = final_export_dir / src_video.name
                    shutil.copy2(src_video, dest_video)
                    log(f"  Vidéo copiée vers export custom: {dest_video}")
                    # Mettre à jour project.json avec chemin custom
                    data = json.loads(pjson.read_text(encoding="utf-8"))
                    data["fichier_final_custom"] = str(dest_video)
                    atomic_write_json(pjson, data)
            except Exception as e:
                log(f"  Copie export custom échouée: {e}")
                log_job_error(job_machine, "export", f"Copie export custom échouée: {e}", exception=e, error_code="EXPORT_COPY_FAILED")

        # --- Resultat ---
        try:
            data = json.loads(pjson.read_text(encoding="utf-8"))
            fichier_final = data.get("fichier_final", "")
            video_path = projet_path / fichier_final if fichier_final else None
            if not video_path or not video_path.exists():
                # fallback: chercher export/video/*.mp4
                candidats = sorted((projet_path / "export" / "video").glob("*.mp4")) if (projet_path / "export" / "video").exists() else []
                if candidats:
                    video_path = candidats[-1]
            exact_ok = data.get("duration_mode") != "exact" or data.get("duration_report", {}).get("within_one_second") is True
            self.resultat["fichier_video"] = str(video_path) if (video_path and video_path.exists() and not montage_failed and exact_ok) else None
            # Vignette (thumbnail)
            # PhotoCraft produit plusieurs PNG intermédiaires. Seul
            # thumbnail.png est l'image finale avec titre et composition;
            # thumbnail_background.png est uniquement le fond.
            thumb_dir = projet_path / "thumbnail"
            manual_rel = str(data.get("thumbnail_file") or "") if str(data.get("thumbnail_mode") or "").lower() == "manual" else ""
            manual_path = (projet_path / manual_rel).resolve() if manual_rel else None
            final_thumb = manual_path if manual_path and projet_path.resolve() in manual_path.parents else thumb_dir / "thumbnail.png"
            if final_thumb.is_file() and final_thumb.stat().st_size > 1024:
                self.resultat["fichier_thumbnail"] = str(final_thumb)
            else:
                candidates = sorted(
                    p for p in thumb_dir.glob("*.png")
                    if p.is_file() and p.stat().st_size > 1024
                    and "background" not in p.stem.lower()
                    and "visual" not in p.stem.lower()
                ) if thumb_dir.exists() else []
                self.resultat["fichier_thumbnail"] = str(candidates[-1]) if candidates else None
            self.resultat["phases"]["video"] = {
                "statut": "termine" if self.resultat.get("fichier_video") else "echec",
                "fichier": self.resultat.get("fichier_video")
            }
            if self.resultat.get("fichier_video"):
                log(f"  VIDEO OK: {self.resultat['fichier_video']}")
            else:
                log("  VIDEO ABSENTE — verifie build_video")
        except Exception as e:
            log(f"  Erreur lecture resultat video: {e}")
            log_job_error(job_machine, "export", f"Lecture résultat échouée: {e}", exception=e, error_code="EXPORT_READ_FAILED")

        video_ok = self.resultat.get("fichier_video") is not None
        thumbnail_ok = self.resultat.get("fichier_thumbnail") is not None

        # Contrôle qualité final non destructif. Il laisse l'automatisation
        # avancer, mais rend les problèmes audibles/visibles dans un rapport
        # persistant au lieu de publier aveuglément une vidéo « terminée ».
        if video_ok:
            try:
                from modules.automation.quality_gate import audit_project as quality_audit
                quality = quality_audit(projet_path, self.resultat["fichier_video"])
                self.resultat["phases"]["quality"] = quality
                log(f"  Qualité finale : {quality['score']}/100", job_id)
                if quality["issues"]:
                    log("  Qualité — " + " | ".join(item["message"] for item in quality["issues"]), job_id)
                data = json.loads(pjson.read_text(encoding="utf-8"))
                data["quality_report"] = {
                    "score": quality["score"],
                    "publish_recommended": quality["publish_recommended"],
                    "checked_at": quality["checked_at"],
                }
                atomic_write_json(pjson, data)
            except Exception as quality_error:
                log(f"  Contrôle qualité non bloquant indisponible: {quality_error}", job_id)

        progress_terminer("video", "termine" if video_ok else "echec",
                          "Video generee" if video_ok else "Echec video")
        progress_terminer("thumbnail", "termine" if thumbnail_ok else "echec",
                          "Vignette generee" if thumbnail_ok else "Echec vignette")
        progress_terminer("export", "termine" if video_ok else "echec",
                          "Export termine" if video_ok else "Echec export")

        # Finaliser le job
        if video_ok:
            # phase_video peut être appelée directement depuis l'Édition ou
            # une reprise, sans passer par executer_pipeline. Dans ce cas, ne
            # jamais laisser l'ancien ``succes=False`` faire croire à l'UI que
            # le rendu valide est en échec.
            self.resultat["succes"] = True
            self.resultat["erreur"] = None
            job_machine.terminer("Job terminé avec succès", {
                "fichier_video": self.resultat.get("fichier_video"),
                "fichier_thumbnail": self.resultat.get("fichier_thumbnail"),
                "export_destination": str(final_export_dir) if export_dest else ""
            })
        else:
            job_machine.echouer("Vidéo non générée", stage="export", recoverable=True)

        return self

    def _attendre_enregistrement_intro(self, projet_nom, timeout=3600, intervalle=4):
        """
        Boucle d'attente : le pipeline reste bloque tant que l'utilisateur
        n'a pas enregistre sa voix pour ce projet. Quand l'audio est detecte,
        on retourne et le pipeline continue tout seul.

        Args:
            projet_nom: nom du projet
            timeout: duree maximale d'attente en secondes (defaut 60 min)
            intervalle: periode de poll en secondes

        Returns:
            dict: {"ok": bool, "audio": str} — audio = chemin du fichier enregistre
        """
        import time as _time
        debut = _time.time()

        # Si l'intro est deja enregistree (trop rapide), ne pas attendre
        try:
            from modules.human_touch.intro_voice import get_intro_projet
            intro = get_intro_projet(projet_nom)
            if intro.get("ok"):
                return {"ok": True, "audio": intro.get("audio", "")}
        except Exception:
            pass

        while _time.time() - debut < timeout:
            _time.sleep(intervalle)
            try:
                from modules.human_touch.intro_voice import get_intro_projet
                intro = get_intro_projet(projet_nom)
                if intro.get("ok"):
                    return {"ok": True, "audio": intro.get("audio", ""),
                            "texte": intro.get("texte", ""),
                            "intro_id": intro.get("intro_id", ""),
                            "fichier": intro.get("fichier", "")}
            except Exception as e:
                log(f"  Attente intro: erreur poll: {e}")

        log("  Attente intro: delai maximum depasse — on continue sans intro")
        return {"ok": False, "audio": ""}

    def _verifier_intro_enregistree(self, projet_nom):
        """
        Verifie si l'utilisateur a enregistre sa voix pour ce projet.
        Met a jour l'etape "intro" dans project.json.

        Returns:
            dict: {"ok": bool, "audio": str}
        """
        if not projet_nom:
            return {"ok": False, "audio": ""}
        projet_path = paths.PROJECTS_DIR / projet_nom
        pjson = projet_path / "project.json"
        try:
            from modules.human_touch.intro_voice import get_intro_projet
            intro = get_intro_projet(projet_nom)
            if intro.get("ok"):
                with open(pjson, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if data.get("etapes", {}).get("intro") == "en_attente":
                    data["etapes"]["intro"] = "termine"
                    atomic_write_json(pjson, data)
                    log(f"  Intro enregistree pour {projet_nom} — etape 'intro' terminee")
                return {"ok": True, "audio": intro.get("audio", "")}
        except Exception as e:
            log(f"  Erreur verification intro: {e}")
        return {"ok": False, "audio": ""}

    def phase_upload(self):
        """Publie uniquement vers les destinations figées dans le projet."""
        log("Phase 4: Upload...")
        progress_etape("upload", "Préparation des destinations de publication...", -1)

        # Touche humaine : verifier si l'intro a ete enregistree (met a jour l'etape)
        projet_nom = self.resultat.get("projet_creer")
        self._verifier_intro_enregistree(projet_nom)
        project_config = {}
        if projet_nom:
            try:
                project_config = json.loads((paths.PROJECTS_DIR / projet_nom / "project.json").read_text(encoding="utf-8"))
            except Exception:
                project_config = {}
        quality = project_config.get("quality_report", {}) if isinstance(project_config, dict) else {}
        # La production reste automatique, mais une publication publique ne
        # doit jamais partir aveuglément si le contrôle final a détecté une
        # vidéo fragile. Le rendu et son rapport restent récupérables dans le
        # projet ; une correction puis une reprise suffit.
        if quality and not quality.get("publish_recommended", True):
            score = quality.get("score", "?")
            message = f"Upload différé : contrôle qualité à {score}/100. Consulte quality_report.json puis relance après correction."
            self.resultat["phases"]["upload"] = {"statut": "quality_hold", "message": message}
            log("  " + message)
            return self
        raw_targets = project_config.get("publish_targets") if isinstance(project_config, dict) else None
        if not isinstance(raw_targets, dict):
            raw_targets = {"youtube": {"enabled": True, "account_id": project_config.get("youtube_account_id") or "default"}}
        from core.channels.context import publication_targets
        targets = publication_targets(raw_targets, project_config.get("channel_snapshot") or self.channel_settings)
        if not any(target.get("enabled") for target in targets.values()):
            self.resultat["phases"]["upload"] = {
                "statut": "non_demande",
                "message": "Aucune plateforme sélectionnée : export local conservé."
            }
            return self
        youtube_account_id = str(targets["youtube"].get("account_id") or "")

        # L'upload necessite OAuth 2.0 (token), pas seulement la cle API
        if targets["youtube"].get("enabled"):
            try:
                from modules.youtube_analyzer.youtube_upload import verifier_compte_upload, upload_video
                verification = verifier_compte_upload(youtube_account_id)
                if not verification.get("ok"):
                    self.resultat["phases"]["upload"] = {
                        "statut": "non_disponible",
                        "message": verification.get("erreur", "Compte YouTube non vérifié.")
                    }
                    log(f"  Compte YouTube non vérifié — upload ignoré : {verification.get('erreur', '?')}")
                    return self
            except Exception as e:
                self.resultat["phases"]["upload"] = {
                    "statut": "erreur",
                    "message": f"Erreur verification OAuth YouTube: {e}"
                }
                log(f"  Erreur verification OAuth YouTube: {e}")
                return self

        # Chercher un fichier video dans le projet genere
        # Ordre de recherche (fiabilite decroissante) :
        #   1. data["fichier_final"] ecrit par build_video (le plus fiable)
        #   2. export/**/*.mp4 (la ou build_video ecrit reellement)
        #   3. *.mp4 / *.mkv en racine projet (fallback)
        projet_nom = self.resultat.get("projet_creer")
        chemin_video = None
        if projet_nom:
            projet_path = paths.PROJECTS_DIR / projet_nom
            try:
                data = json.loads((projet_path / "project.json").read_text(encoding="utf-8"))
            except Exception:
                data = {}
            fichier_final = data.get("fichier_final") or ""
            if fichier_final:
                p = projet_path / fichier_final
                if p.exists():
                    chemin_video = str(p)

            if not chemin_video:
                for ext in ("*.mp4", "*.mkv", "*.mov", "*.webm"):
                    candidats = sorted(projet_path.glob("export/**/" + ext))
                    if candidats:
                        chemin_video = str(candidats[-1])
                        break
            if not chemin_video:
                for ext in ("*.mp4", "*.mkv", "*.mov", "*.webm"):
                    candidats = list(projet_path.glob(ext))
                    if candidats:
                        chemin_video = str(candidats[0])
                        break

        if not chemin_video:
            self.resultat["phases"]["upload"] = {
                "statut": "pas_de_video",
                "message": "Aucune vidéo produite. Génère d'abord la vidéo (étape vidéo)."
            }
            log("  OAuth OK mais aucune video a uploader")
            return self

        # Publier vers les comptes explicitement choisis pour ce projet.
        try:
            suggestion = self.resultat.get("suggestion", {})
            titre = suggestion.get("titre", projet_nom)
            description = suggestion.get("description", "Genere par StudioIA-Next")
            try:
                from services.media.credits import append_credits_to_description, write_project_credits
                project_path = paths.PROJECTS_DIR / projet_nom
                write_project_credits(project_path)
                description = append_credits_to_description(description, project_path)
            except Exception as exc:
                log(f"Crédits médias indisponibles pour l'upload : {exc}")
            tags = suggestion.get("mots_cles", [])
            resultats = []
            if targets["youtube"].get("enabled"):
                thumbnail_path = str((paths.PROJECTS_DIR / projet_nom / "thumbnail" / "thumbnail.png")) if projet_nom else ""
                if not Path(thumbnail_path).is_file():
                    thumbnail_path = str(self.resultat.get("fichier_thumbnail") or "")
                if not thumbnail_path or not Path(thumbnail_path).is_file():
                    log("  Miniature YouTube absente : la vidéo partira sans vignette et l'état le signalera.")
                resultat = upload_video(
                    chemin_video=chemin_video, titre=titre, description=description,
                    tags=tags, privacy_status="private", account_id=youtube_account_id,
                    chemin_thumbnail=thumbnail_path if thumbnail_path and Path(thumbnail_path).is_file() else None,
                )
                resultats.append(("YouTube", resultat))
            if targets["tiktok"].get("enabled"):
                from modules.tiktok.tiktok_platform import publish_video as publish_tiktok
                resultat = publish_tiktok(str(targets["tiktok"].get("account_id") or ""), chemin_video, titre, privacy_level="SELF_ONLY")
                resultats.append(("TikTok", resultat))
            if targets["facebook"].get("enabled"):
                from modules.facebook.facebook_platform import publish_video as publish_facebook
                resultat = publish_facebook(str(targets["facebook"].get("account_id") or ""), chemin_video, titre, description)
                resultats.append(("Facebook", resultat))
            ok = all(bool(result.get("ok")) for _, result in resultats)
            summary_parts = []
            for platform, result in resultats:
                message = result.get("message") or ("terminé" if result.get("ok") else "échec")
                if platform == "YouTube" and result.get("ok"):
                    if result.get("thumbnail_ok"):
                        message += " — miniature confirmée"
                    else:
                        message += " — miniature non confirmée: " + str(result.get("thumbnail_error") or "raison non fournie")
                summary_parts.append(f"{platform}: {message}")
            summary = "; ".join(summary_parts)
            self.resultat["phases"]["upload"] = {
                "statut": "termine" if ok else "erreur",
                "message": summary or "Aucune destination exécutée",
                "destinations": {platform.lower(): result for platform, result in resultats},
            }
            log("  Upload: " + summary)
        except Exception as e:
            self.resultat["phases"]["upload"] = {
                "statut": "erreur",
                "message": f"Erreur upload: {e}"
            }
            log(f"  Erreur upload: {e}")

        return self

    def _creer_projet(self, suggestion):
        """Cree un projet dans projects/ a partir d'une suggestion"""
        import re

        projects_path = paths.PROJECTS_DIR

        # Generer un nom de dossier
        titre = suggestion.get("titre", "contenu_automatique")
        nom_dossier = titre.lower()
        nom_dossier = re.sub(r'[^a-z0-9]+', '_', nom_dossier)[:40]
        nom_dossier = nom_dossier.strip('_')

        if not nom_dossier:
            nom_dossier = f"auto_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

        projet_path = projects_path / nom_dossier
        if projet_path.exists():
            nom_dossier = f"{nom_dossier}_{datetime.now().strftime('%H%M%S')}"
            projet_path = projects_path / nom_dossier

        projet_path.mkdir(parents=True, exist_ok=True)
        # Sous-dossiers attendus par generate_script / build_video
        (projet_path / "chapters").mkdir(exist_ok=True)
        (projet_path / "audio").mkdir(exist_ok=True)
        (projet_path / "images").mkdir(exist_ok=True)
        (projet_path / "export").mkdir(exist_ok=True)

        # Creer project.json
        duree = self.target_duration_minutes or suggestion.get("duree_recommandee_minutes") or self._estimer_duree()
        duration_mode = self.duration_mode or "exact"
        etapes = {
            "script": "en_attente",
            "chapitres": "en_attente",
            "audio": "en_attente",
            "musique_fond": "en_attente",
            "images": "en_attente",
            "video": "en_attente",
            "thumbnail": "en_attente",
            "upload": "en_attente"
        }

        # Touche humaine activee -> ajouter une etape "intro" :
        # le pipeline genere d'abord le texte, attend l'enregistrement de la voix,
        # puis la video sera construite avec l'intro fusionnee en debut.
        human_touch = self.config.get("human_touch", {})
        if human_touch.get("actif", False):
            etapes = {
                "intro": "en_attente",
                **etapes
            }

        type_contenu = normalize_content_type(suggestion.get("type", "general"))
        content_profile = resolve_content_profile(type_contenu, self.profil_id)
        voice_id = automation_tts_voice_id(
            self.tts_engine, str(suggestion.get("langue") or self.channel_language), self.config,
            requested_voice_id=self.tts_voice_id,
        )
        from modules.tts.voix_config import get_voix_config
        voice_profile = get_voix_config(voice_id) or {}
        from core.channels.context import channel_snapshot
        project_data = stamp_project_profile({
            "id": nom_dossier,
            "sujet": suggestion.get("description", suggestion.get("titre", "")),
            "type_contenu": type_contenu,
            "content_profile": content_profile,
            "langue": suggestion.get("langue") or self.channel_language,
            "duree_cible_minutes": duree,
            # L'automatisation vise la durée demandée à la seconde au rendu.
            # Le script reçoit un budget majoré, puis le montage ajuste le débit
            # dans une plage limitée sans couper la narration.
            "duration_mode": duration_mode,
            "duration_tolerance_minutes": 1.0 if duration_mode == "natural" else 0.0,
            # Historical automation jobs under-shot their target when chapters
            # were budgeted at 130 wpm. 145 plus a bounded chapter completion
            # gives the measured render enough material for exact retiming.
            "script_target_wpm": int((self.config.get("automation") or {}).get("script_target_wpm", 145)),
            # Le choix fait dans Automatisation est attaché au projet ; une
            # reprise ne doit jamais revenir silencieusement à Pexels.
            "mode_visuel": self.mode_visuel or self.config.get("mode_visuel", "intelligent"),
            "tts_voix": voice_id,
            "tts_engine": self.tts_engine,
            "tts": {
                "voice_id": voice_id,
                "engine": self.tts_engine,
                "voice_key": str(voice_profile.get("voix") or ""),
                "strict": True,
                "fallback": "xtts" if self.tts_engine == "huggingface" else "",
            },
            "tts_hf_voice_route": str((self.config.get("tts") or {}).get("hf_voice_route") or "personal_then_public"),
            "tts_hf_wait_for_network": self.hf_wait_for_network,
            "channel_profile_id": self.channel_profile_id,
            "channel_name": str(self.channel_settings.get("name") or ""),
            "channel_snapshot": channel_snapshot(self.channel_settings),
            "youtube_account_id": self.youtube_account_id,
            "youtube_channel_id": self.channel_settings.get("youtube_channel_id", ""),
            "publish_targets": self.publish_targets,
            "directives": suggestion.get("directives"),
            "meta": {
                "profil": content_profile,
                "genere_le": datetime.now().isoformat(),
                "automatique": True,
                "duree_cible": duree,
                "mots_cles": suggestion.get("mots_cles", []),
                "touche_humaine": bool(human_touch.get("actif", False))
            },
            "etapes": etapes
        })

        atomic_write_json(projet_path / "project.json", project_data)

        return nom_dossier

    def _estimer_duree(self):
        """Estime la duree du contenu basee sur les performances passees"""
        try:
            perf = self.resultat.get("phases", {}).get("performances", {})
            duree_moy = perf.get("duree_moyenne", 0)
            if duree_moy > 0:
                return int(duree_moy)
        except:
            pass
        return 10  # 10 minutes par defaut

    def executer(self, force_generer=False):
        """
        Execute le pipeline complet.

        Args:
            force_generer: Si True, lance la generation du contenu
                          (pas seulement l'analyse et la decision)

        Returns:
            dict: Resultat complet du pipeline
        """
        # NOUVEAU : Vérifier et récupérer les jobs en cours au démarrage
        self._recuperer_jobs_au_demarrage()

        log("=== PIPELINE AUTOMATIQUE ===")
        log(f"Profil: {self.profil_id}")
        progress_init(step_weights=DEFAULT_STEP_WEIGHTS)

        try:
            if force_generer:
                from modules.automation.resource_manager import wait_for_resources

                def _resource_wait(report):
                    progress_etape("analyse", "Ressources occupées — attente automatique : " + "; ".join(report["reasons"]), -1)

                resource_report = wait_for_resources(
                    max_wait_seconds=int(self.config.get("resource_wait_max_seconds", 300)),
                    on_wait=_resource_wait,
                )
                self.resultat["phases"]["resources"] = resource_report
                if not resource_report["ok"]:
                    raise RuntimeError(
                        "Ressources toujours trop occupées après attente automatique : "
                        + "; ".join(resource_report["reasons"])
                    )
            # Un pré-vol court évite de lancer plusieurs heures de TTS ou de
            # téléchargement alors que FFmpeg, FFprobe ou le disque rendent
            # l'export impossible. Les fournisseurs optionnels restent des
            # avertissements afin que les reprises locales ne soient jamais
            # bloquées inutilement.
            preflight = run_preflight(self.config)
            self.resultat["phases"]["preflight"] = preflight
            if preflight["warnings"]:
                log("Pré-vol — avertissements: " + ", ".join(preflight["warnings"]))
            if force_generer and not preflight["ok"]:
                details = "; ".join(
                    preflight["checks"][name]["message"]
                    for name in preflight["blocking"]
                )
                raise RuntimeError(f"Pré-vol bloquant : {details}")
            self.phase_analyse()
            self.phase_decision()
            self.phase_production(force_generer=force_generer)
            if force_generer and self.resultat.get("projet_creer"):
                self.phase_video(self.resultat["projet_creer"])
            self.phase_upload()
            progress_etape("fini", "Pipeline termine avec succes", 100)

            self.resultat["succes"] = True
            log("=== PIPELINE TERMINE ===")
        except Exception as e:
            self.resultat["succes"] = False
            self.resultat["erreur"] = str(e)
            log(f"ERREUR: {e}")

        progress_fin(erreur=self.resultat.get("erreur"), resultat=self.resultat)
        return self.resultat

    def _recuperer_jobs_au_demarrage(self):
        """
        Vérifie au démarrage s'il y a des jobs récupérables et les relance.
        Appelé automatiquement dans executer().
        """
        try:
            from modules.automation.progress import charger_jobs_recuperables
            jobs = charger_jobs_recuperables()
            if jobs:
                log(f"  {len(jobs)} job(s) récupérable(s) détecté(s) au démarrage")
                for job_info in jobs:
                    log(f"    - {job_info['project_id']} ({job_info['state']}) pct={job_info['progress_pct']}%")
                    # Pour l'instant, on log seulement. La reprise complète
                    # se fera via l'API /api/automation/resume-job
                    # ou automatiquement si auto_resume_on_restart est activé
                    unified_cfg = get_config()
                    if unified_cfg.pipeline.auto_resume_on_restart:
                        log(f"    -> Reprise automatique activée pour {job_info['project_id']}")
                        # Marquer pour reprise (le job sera repris quand l'utilisateur lance le pipeline)
                        # Ici on ne fait que logger ; la reprise réelle nécessite interaction utilisateur
        except Exception as e:
            log(f"  Erreur vérification jobs récupérables: {e}")


def executer_pipeline(profil_id="prayer", force_generer=False, directives=None,
                      automation_sans_touch=False, skip_script_review=False,
                      mode_visuel=None, channel_profile_id="", publish_targets=None,
                      target_duration_minutes=None, duration_mode=None,
                      tts_engine=None, hf_wait_for_network=False, tts_voice_id=None):
    """
    Fonction de convenience pour lancer le pipeline.

    Args:
        profil_id: Profil a utiliser
        force_generer: Lancer la production ou seulement analyser/decider
        directives: Consignes libres de l'utilisateur (citer, interdire,
                    commentateurs...) portees dans project.json puis respectees
                    par le generateur de texte.

    Returns:
        dict: Resultat du pipeline
    """
    pipeline = PipelineAutomation(profil_id=profil_id, directives=directives,
                                  skip_script_review=skip_script_review,
                                  mode_visuel=mode_visuel,
                                  channel_profile_id=channel_profile_id,
                                  publish_targets=publish_targets,
                                  target_duration_minutes=target_duration_minutes,
                                  duration_mode=duration_mode,
                                  tts_engine=tts_engine,
                                  hf_wait_for_network=hf_wait_for_network,
                                  tts_voice_id=tts_voice_id)
    # Le mode Automation doit rester non-interactif : une ancienne préférence
    # Touch Human ne doit jamais mettre le pipeline en attente d'un collage ou
    # d'un enregistrement manuel. L'édition conserve son comportement normal.
    if automation_sans_touch:
        pipeline.config.setdefault("human_touch", {})["actif"] = False
    return pipeline.executer(force_generer=force_generer)


def reprendre_job_cli(projet_id: str, project_type: str = "long_video"):
    """
    Reprend un job existant depuis son état persisté (.job_state.json).

    Utilisé par:
    - Le scheduler nocturne (jobs de type "repair")
    - L'API /api/automation/resume-job
    - Le veilleur auto-réparation

    Logique:
    1. Charger le JobStateMachine du projet
    2. Déterminer l'étape actuelle (state)
    3. Reprendre à partir de cette étape:
       - SCRIPT_PRET / EN_ATTENTE_REVUE_SCRIPT -> phase_video (montage)
       - VOIX_EN_GENERATION -> phase_video (audio déjà partiel)
       - MEDIAS_EN_GENERATION -> phase_video (medias déjà partiel)
       - ASSEMBLAGE -> phase_video (montage)
       - EXPORT -> phase_video (export)
       - RECUPERABLE -> déterminer la dernière étape réussie puis reprendre
    """
    from modules.automation.job_state import JobState

    log(f"=== REPRISE JOB [{project_type}] {projet_id} ===")

    # Charger JobStateMachine
    try:
        from modules.automation.job_state import JobStateMachine
        job_machine = JobStateMachine(projet_id, project_type)
    except Exception as e:
        log(f"  Impossible de charger JobStateMachine: {e}")
        return {"ok": False, "erreur": str(e)}

    state = job_machine.state
    log(f"  État actuel: {state.value}")

    # Créer le pipeline pour la reprise
    pipeline = PipelineAutomation(profil_id="prayer")
    pipeline._job_machine = job_machine

    # Déterminer où reprendre
    if state in (JobState.SCRIPT_PRET, JobState.EN_ATTENTE_REVUE_SCRIPT, JobState.SCRIPT_APPROUVE):
        # Script déjà généré -> reprendre au montage vidéo
        log("  Reprise: phase_video (script déjà prêt)")
        try:
            pipeline.phase_video(projet_nom=projet_id)
            return {"ok": True, "projet": projet_id, "etape": "video"}
        except Exception as e:
            log(f"  Erreur phase_video: {e}")
            job_machine.echouer(str(e), stage="video", recoverable=True)
            return {"ok": False, "projet": projet_id, "erreur": str(e)}

    elif state in (JobState.VOIX_EN_GENERATION, JobState.MEDIAS_EN_GENERATION,
                   JobState.ASSEMBLAGE, JobState.EXPORT):
        # Déjà en cours de vidéo -> reprendre phase_video (idempotente)
        log("  Reprise: phase_video (état intermédiaire vidéo)")
        try:
            pipeline.phase_video(projet_nom=projet_id)
            return {"ok": True, "projet": projet_id, "etape": "video"}
        except Exception as e:
            log(f"  Erreur phase_video: {e}")
            job_machine.echouer(str(e), stage="video", recoverable=True)
            return {"ok": False, "projet": projet_id, "erreur": str(e)}

    elif state == JobState.RECUPERABLE:
        # Déterminer la dernière étape réussie dans job_state.json
        last_step = ""
        for step in reversed(job_machine.data.steps):
            if step.get("statut") == "termine":
                last_step = step.get("nom", "")
                break
        log(f"  Reprise depuis RECUPERABLE — dernière étape: {last_step}")
        if last_step in ("script", "script_review"):
            try:
                pipeline.phase_video(projet_nom=projet_id)
                return {"ok": True, "projet": projet_id, "etape": "video"}
            except Exception as e:
                log(f"  Erreur phase_video: {e}")
                job_machine.echouer(str(e), stage="video", recoverable=True)
                return {"ok": False, "projet": projet_id, "erreur": str(e)}
        else:
            # Reprendre depuis le début (script manquant)
            log("  Reprise: nouvelle génération complète")
            try:
                resultat = pipeline.executer(force_generer=True)
                return {"ok": resultat.get("succes", False), "projet": projet_id,
                        "erreur": resultat.get("erreur")}
            except Exception as e:
                log(f"  Erreur executer: {e}")
                job_machine.echouer(str(e), stage="production", recoverable=True)
                return {"ok": False, "projet": projet_id, "erreur": str(e)}

    elif state == JobState.EN_GENERATION:
        # Génération en cours -> reprendre depuis le début (le script est peut-être partiel)
        log("  Reprise: nouvelle génération (état EN_GENERATION)")
        try:
            resultat = pipeline.executer(force_generer=True)
            return {"ok": resultat.get("succes", False), "projet": projet_id,
                    "erreur": resultat.get("erreur")}
        except Exception as e:
            log(f"  Erreur executer: {e}")
            job_machine.echouer(str(e), stage="production", recoverable=True)
            return {"ok": False, "projet": projet_id, "erreur": str(e)}

    else:
        # États non reprenables (CREATED, EN_FILE_ATTENTE, TERMINE, ECHEC, etc.)
        log(f"  État {state.value} non reprenable via resume-job")
        return {"ok": False, "projet": projet_id,
                "erreur": f"État {state.value} non reprenable"}


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Pipeline d'automatisation StudioIA")
    parser.add_argument("--resume-job", action="store_true",
                        help="Reprendre un job existant (mode scheduler/repair)")
    parser.add_argument("--projet-id", default="", help="ID projet à reprendre")
    parser.add_argument("--project-type", default="long_video",
                        choices=["short", "long_video"], help="Type de projet")
    parser.add_argument("--force", action="store_true",
                        help="Forcer la génération (mode preview sinon)")
    args = parser.parse_args()

    if args.resume_job:
        if not args.projet_id:
            print("ERREUR: --projet-id requis avec --resume-job")
            sys.exit(1)
        resultat = reprendre_job_cli(args.projet_id, args.project_type)
        print(json.dumps(resultat, ensure_ascii=False, indent=2))
        sys.exit(0 if resultat.get("ok") else 1)
    else:
        resultat = executer_pipeline(force_generer=args.force)
        print(json.dumps(resultat, ensure_ascii=False, indent=2))
