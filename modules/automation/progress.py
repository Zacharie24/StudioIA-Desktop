# -*- coding: utf-8 -*-
"""
progress.py — Suivi de progression du pipeline automatique

Le pipeline (ou generate_script) ecrit son avancement ici a chaque etape.
L'interface web lit cet etat via /api/automation/progress (polling).

Un seul pipeline peut tourner a la fois (verrou + flag en_cours).

NOUVEAU : Intégration avec JobStateMachine pour persistance et reprise.
Le state global en mémoire est maintenu pour compatibilité API existante,
mais la source de vérité devient le fichier .job_state.json par projet.

NOUVEAU : Calcul de progression pondéré basé sur les étapes configurables.
"""

import threading
import time
import uuid
import json
import copy
from datetime import datetime
from pathlib import Path
import sys

# Import robuste pour core.paths et job_state
try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(_rac))
    from core import paths

try:
    from modules.automation.job_state import (
        JobStateMachine, lister_jobs_recuperables, JobState, atomic_write_json,
    )
except ImportError:
    JobStateMachine = None
    lister_jobs_recuperables = None
    JobState = None
    atomic_write_json = None

# Les fonctions ci-dessous peuvent sauvegarder l'etat pendant qu'une autre
# mutation tient deja le verrou. RLock evite de bloquer le pipeline dans ce cas.
_lock = threading.RLock()
_etat = {
    "en_cours": False,
    "demarre_le": None,
    "termine_le": None,
    "elapsed_seconds": 0.0,
    "etape": "",
    "message": "",
    "pct": 0,
    "detail": "",
    "etapes": [],
    "erreur": None,
    "resultat": None,
    "attente_humaine": False,
    # Nouveaux champs pour job state
    "job_state": "CREATED",
    "job_id": "",
    "project_id": "",
    "project_type": "",
    # Sous-statut granulaire pour progression détaillée
    "sub_status": {
        "stage": "",
        "elapsed_seconds": 0,
        "last_activity": "",
        "items_completed": 0,
        "items_total": 0,
        "current_item": "",
    },
}

# Référence vers le JobStateMachine actif (pour le job en cours)
_active_job_machine: JobStateMachine = None
_started_monotonic = None
_snapshot_loaded = False
_PROGRESS_SNAPSHOT = paths.DATA_DIR / "data" / "automation" / "progress_snapshot.json"


def _persist_snapshot():
    """Conserve un instantane lisible apres navigation ou redemarrage serveur."""
    if atomic_write_json is None:
        return
    try:
        with _lock:
            snapshot = copy.deepcopy(_etat)
            snapshot["saved_at"] = time.time()
            snapshot["snapshot_version"] = 1
        atomic_write_json(_PROGRESS_SNAPSHOT, snapshot)
    except (OSError, TypeError, ValueError):
        # Le suivi ne doit jamais pouvoir interrompre une generation.
        pass


def _restore_snapshot_if_needed():
    """Hydrate l'API au demarrage au lieu de retourner un faux etat a 0 %."""
    global _snapshot_loaded
    with _lock:
        if _snapshot_loaded or _etat.get("job_id"):
            return
        _snapshot_loaded = True
    try:
        with open(_PROGRESS_SNAPSHOT, "r", encoding="utf-8-sig") as stream:
            saved = json.load(stream)
    except (OSError, json.JSONDecodeError, TypeError):
        return
    if not isinstance(saved, dict) or not saved.get("job_id"):
        return

    with _lock:
        for key in _etat:
            if key in saved:
                _etat[key] = copy.deepcopy(saved[key])
        # Un redemarrage de processus ne peut pas conserver le thread Python
        # qui effectuait la generation. On affiche donc exactement ou le job
        # s'est arrete, avec un statut recuperable, plutot que 0 % ou un faux
        # pipeline encore actif.
        if _etat.get("en_cours"):
            _etat["en_cours"] = False
            _etat["attente_humaine"] = False
            _etat["job_state"] = "RECOVERABLE"
            _etat["message"] = "Pipeline interrompu par un redemarrage — reprise disponible"
            _etat["detail"] = (
                "Le dernier avancement a ete restaure. Ouvre l'Atelier pour reprendre "
                "le projet sans creer un nouveau lot."
            )
            _etat["elapsed_seconds"] = float(saved.get("elapsed_seconds") or 0)
            _etat["termine_le"] = time.time()
    _persist_snapshot()


def _elapsed():
    if _etat.get("termine_le") is not None:
        return _etat.get("elapsed_seconds", 0.0)
    return max(0.0, time.monotonic() - _started_monotonic) if _started_monotonic is not None else 0.0


def _save_timing(report):
    """One tiny write at completion only. Never write project/job files."""
    try:
        directory = paths.DATA_DIR / "data" / "pipeline_timings"
        directory.mkdir(parents=True, exist_ok=True)
        # Internal UUID, not an externally supplied job id or path.
        target = directory / (uuid.uuid4().hex + ".json")
        target.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass  # Telemetry must never fail a finished generation.

# ============================================================
# CALCUL DE PROGRESSION PONDÉRÉ (Phase 7)
# ============================================================

# Poids par défaut des étapes du pipeline (somme = 100)
# Ces valeurs représentent le "coût" relatif de chaque étape
DEFAULT_STEP_WEIGHTS = {
    # Phase analyse/decision
    "analyse": 5,
    "decision": 10,
    # Phase production (création projet + script)
    "production": 5,       # création projet
    "script": 15,          # plan + chapitres (le plus lourd CPU)
    "script_review": 0,    # pause attente utilisateur - pas de progression
    # Phase vidéo
    "audio": 10,           # TTS
    "musique_fond": 5,     # musique
    "images": 10,          # téléchargement images
    "video": 20,           # montage (le plus long)
    "thumbnail": 5,        # vignette
    "export": 10,          # export final
    # Phase upload
    "upload": 5,
    # Touche humaine
    "intro": 0,            # attente enregistrement - pas de progression auto
}

# Configuration active (peut être surchargée par projet)
_active_step_weights = DEFAULT_STEP_WEIGHTS.copy()
_completed_steps = set()  # étapes marquées "terminé"
_current_step = None


def configure_step_weights(weights: dict):
    """Configure les poids des étapes pour ce run de pipeline.

    Args:
        weights: dict {nom_etape: poids} — la somme sera normalisée à 100.
    """
    global _active_step_weights
    if not weights:
        _active_step_weights = DEFAULT_STEP_WEIGHTS.copy()
        return

    total = sum(weights.values())
    if total > 0:
        # Normaliser à 100
        _active_step_weights = {k: round(v * 100 / total) for k, v in weights.items()}
    else:
        _active_step_weights = DEFAULT_STEP_WEIGHTS.copy()


def get_step_weights() -> dict:
    """Retourne les poids actuels."""
    return _active_step_weights.copy()


def reset_step_tracking():
    """Remet à zéro le suivi des étapes (nouveau pipeline)."""
    global _completed_steps, _current_step
    _completed_steps = set()
    _current_step = None


def _calculate_weighted_pct(current_step: str = None) -> int:
    """Calcule le pourcentage pondéré basé sur les étapes terminées + étape courante.

    Logique:
    - Étapes terminées: 100% de leur poids
    - Étape courante: 50% de son poids (estimation milieu)
    - Étapes futures: 0%
    """
    global _completed_steps, _current_step

    if current_step:
        _current_step = current_step

    total = sum(_active_step_weights.values())
    if total == 0:
        return 0

    earned = 0
    for step, weight in _active_step_weights.items():
        if step in _completed_steps:
            earned += weight
        elif step == _current_step:
            earned += weight * 0.5  # estimation milieu d'étape

    return min(100, round(earned * 100 / total))


def mark_step_completed(step_name: str):
    """Marque une étape comme terminée pour le calcul pondéré."""
    global _completed_steps
    _completed_steps.add(step_name)


def init(project_id: str = "", project_type: str = "long_video", job_id: str = "", step_weights: dict = None):
    """Reinitialise l'etat pour un nouveau lancement.

    Args:
        project_id: ID du projet (pour JobStateMachine)
        project_type: "short" ou "long_video"
        job_id: ID du job optionnel
        step_weights: Poids personnalisés pour les étapes {etape: poids}
    """
    global _active_job_machine, _started_monotonic
    # Le job doit être annulable dès le premier appel externe, pas seulement
    # à la phase vidéo.
    job_id = str(job_id or f"run_{uuid.uuid4().hex[:12]}")
    with _lock:
        _etat["en_cours"] = True
        _etat["demarre_le"] = time.time()
        _started_monotonic = time.monotonic()
        _etat["termine_le"] = None
        _etat["elapsed_seconds"] = 0.0
        _active_job_machine = None
        _etat["etape"] = "demarrage"
        _etat["message"] = "Demarrage du pipeline..."
        _etat["pct"] = 0
        _etat["detail"] = ""
        _etat["etapes"] = []
        _etat["erreur"] = None
        _etat["resultat"] = None
        _etat["attente_humaine"] = False
        _etat["job_state"] = "CREATED"
        _etat["job_id"] = job_id
        _etat["project_id"] = project_id
        _etat["project_type"] = project_type
        _etat["sub_status"] = {
            "stage": "",
            "elapsed_seconds": 0,
            "last_activity": "",
            "items_completed": 0,
            "items_total": 0,
            "current_item": "",
        }

        # Initialiser le calcul pondéré
        configure_step_weights(step_weights)
        reset_step_tracking()

        # Initialiser JobStateMachine si dispo
        if JobStateMachine and project_id:
            _active_job_machine = JobStateMachine(project_id, project_type, job_id)
            _active_job_machine.demarrer()
            _sync_from_job_machine()

    _persist_snapshot()

    try:
        from modules.automation.cancellation import get_cancellation_token
        get_cancellation_token(job_id, create=True)
    except Exception:
        pass


def etape(nom, message, pct, detail="", sub_status: dict = None):
    """Positionne l'etape en cours et ajoute un marqueur si inconnu.

    NOUVEAU: Si pct n'est pas fourni (ou -1), calcule le % pondéré automatiquement.
    Pour compatibilité, on accepte encore l'ancien usage avec pct explicite.

    Args:
        sub_status: dict optionnel avec clés stage, elapsed_seconds, last_activity,
                    items_completed, items_total, current_item
    """
    with _lock:
        if _etat.get("termine_le") is not None:
            return
        _etat["etape"] = nom
        _etat["message"] = message
        _etat["detail"] = detail

        # Calcul pondéré si pct non fourni ou négatif
        if pct is None or pct < 0:
            _etat["pct"] = _calculate_weighted_pct(nom)
        else:
            _etat["pct"] = max(0, min(100, pct))

        # Sous-statut granulaire
        if sub_status:
            _etat["sub_status"].update({
                k: v for k, v in sub_status.items()
                if k in ("stage", "elapsed_seconds", "last_activity", "items_completed", "items_total", "current_item")
            })
            if "last_activity" in sub_status:
                _etat["sub_status"]["elapsed_seconds"] = 0
                _etat["sub_status"]["_last_activity_ts"] = datetime.now().isoformat()

        if not any(e["nom"] == nom and e["statut"] == "en_cours" for e in _etat["etapes"]):
            _etat["etapes"].append({
                "nom": nom, "message": message, "pct": _etat["pct"], "statut": "en_cours"
            })
    _persist_snapshot()


def terminer_etape(nom, statut="termine", message=""):
    """Marque une etape comme terminee (ou en erreur) et met à jour le % pondéré."""
    with _lock:
        if _etat.get("termine_le") is not None:
            return
        for e in _etat["etapes"]:
            if e["nom"] == nom:
                e["statut"] = statut
                if message:
                    e["message"] = message

        # Marquer l'étape comme terminée pour le calcul pondéré
        if statut == "termine":
            mark_step_completed(nom)
            # Mettre à jour le % global
            _etat["pct"] = _calculate_weighted_pct()
    _persist_snapshot()


def attendre_humaine(message, pct):
    """Pipeline en attente de l'enregistrement de la voix (touche humaine)."""
    with _lock:
        _etat["attente_humaine"] = True
        _etat["etape"] = "intro"
        _etat["message"] = message
        _etat["pct"] = pct
        _etat["detail"] = "Enregistre ta voix dans la page /human-touch"
    _persist_snapshot()


def reprendre(message="", pct=None):
    """L'enregistrement a ete detecte : on quitte l'attente."""
    with _lock:
        _etat["attente_humaine"] = False
        if message:
            _etat["message"] = message
        if pct is not None:
            _etat["pct"] = pct
    _persist_snapshot()


def fin(erreur=None, resultat=None):
    """Pipeline termine (succes ou erreur)."""
    global _active_job_machine
    finished_job_id = ""
    job_machine_to_finalize = None
    terminal_error = ""
    terminal_stage = ""
    terminal_result = None
    with _lock:
        # Repeated completion callbacks must not change the measured duration.
        if _etat.get("termine_le") is not None:
            return
        finished_job_id = str(_etat.get("job_id") or "")
        _etat["elapsed_seconds"] = _elapsed()
        _etat["termine_le"] = time.time()
        _etat["en_cours"] = False
        _etat["attente_humaine"] = False
        if not erreur and isinstance(resultat, dict):
            erreur = resultat.get("erreur")
            if resultat.get("fait") is False and resultat.get("erreurs"):
                erreur = "; ".join(map(str, resultat["erreurs"]))
        if not erreur and _etat.get("job_state") in {"FAILED", "PARTIAL", "RECOVERABLE"}:
            erreur = _etat.get("erreur") or "Pipeline incomplet : consulte les erreurs du projet."
        _etat["erreur"] = erreur
        _etat["resultat"] = resultat
        cancelled = _etat.get("job_state") in {"CANCELLED", "STOPPED", "INTERRUPTED"}
        if erreur or cancelled:
            _etat["pct"] = min(_etat["pct"], 99)
            _etat["message"] = f"Erreur: {erreur}" if erreur else "Génération arrêtée"
            if not cancelled:
                _etat["job_state"] = "FAILED"
        else:
            _etat["pct"] = 100
            _etat["job_state"] = "COMPLETED"
            _etat["etape"] = "termine"
            _etat["message"] = "Pipeline terminé"
            _etat["detail"] = ""
        for step in _etat["etapes"]:
            if step.get("statut") == "en_cours":
                step["statut"] = "erreur" if erreur else ("arrete" if cancelled else "termine")
        # La progression globale et le fichier .job_state.json doivent finir
        # ensemble. Sans cette synchronisation, un Short échoué s'affichait
        # encore « GENERATING » dans l'Atelier alors que l'API disait déjà
        # « terminé avec erreur ».
        job_machine_to_finalize = _active_job_machine
        terminal_error = str(erreur or "")
        terminal_stage = str(_etat.get("etape") or "pipeline")
        terminal_result = resultat if isinstance(resultat, dict) else None
        timing = {key: _etat.get(key) for key in (
            "job_id", "project_id", "project_type", "demarre_le", "termine_le", "elapsed_seconds", "job_state")}
        timing["includes_waits"] = True
        _active_job_machine = None

    if job_machine_to_finalize:
        try:
            if terminal_error:
                job_machine_to_finalize.echouer(
                    terminal_error, stage=terminal_stage,
                    recoverable=False,
                    message=f"Erreur: {terminal_error}",
                )
            elif not cancelled:
                job_machine_to_finalize.terminer(
                    "Job terminé avec succès", result=terminal_result,
                )
        except Exception:
            # La progression reste disponible même si l'écriture secondaire du
            # statut rencontre un problème de disque ou de verrou Windows.
            pass

    _save_timing(timing)
    _persist_snapshot()

    # Un jeton d'annulation représente un travail réellement actif. Le garder
    # après succès/échec fait apparaître des jobs fantômes au redémarrage et
    # peut bloquer une nouvelle génération.
    if finished_job_id:
        try:
            from modules.automation.cancellation import remove_cancellation_token
            remove_cancellation_token(finished_job_id)
        except Exception:
            pass


def get():
    """Copie de l'etat courant (thread-safe)."""
    _restore_snapshot_if_needed()
    with _lock:
        d = copy.deepcopy(_etat)
        d["elapsed_seconds"] = _elapsed()
        # Calculer elapsed_seconds depuis la dernière activité
        if "sub_status" in d and "last_activity" in d["sub_status"]:
            # Si un timestamp a été stocké, calculer l'écart
            if d["sub_status"].get("_last_activity_ts"):
                try:
                    from datetime import datetime
                    ts = datetime.fromisoformat(d["sub_status"]["_last_activity_ts"])
                    d["sub_status"]["elapsed_seconds"] = int((datetime.now() - ts).total_seconds())
                except Exception:
                    pass
        return d


def _sync_from_job_machine():
    """Synchronise _etat global depuis le JobStateMachine actif."""
    global _active_job_machine
    if _active_job_machine:
        prog = _active_job_machine.get_progress_dict()
        _etat.update(prog)


def _sync_to_job_machine():
    """Synchronise le JobStateMachine actif depuis _etat global (pour compatibilité)."""
    global _active_job_machine
    if _active_job_machine:
        # Mettre à jour les champs principaux
        _active_job_machine.transitionner(
            JobState(_etat.get("job_state", "CREATED")),
            message=_etat.get("message", ""),
            detail=_etat.get("detail", ""),
            pct=_etat.get("pct"),
            stage=_etat.get("etape", ""),
            error=_etat.get("erreur") or ""
        )


def set_job_state(job_state: str, message: str = "", detail: str = "", pct: int = None, stage: str = ""):
    """Met à jour le job_state (pour transitions explicites)."""
    global _active_job_machine
    with _lock:
        _etat["job_state"] = job_state
        if message:
            _etat["message"] = message
        if detail:
            _etat["detail"] = detail
        if pct is not None:
            _etat["pct"] = max(0, min(100, pct))
        if stage:
            _etat["etape"] = stage
        if _active_job_machine and JobState:
            try:
                _active_job_machine.transitionner(JobState(job_state), message, detail, pct, stage)
            except Exception:
                pass
    _persist_snapshot()


def set_export_destination(path: str):
    """Définit la destination d'export custom pour le job actif."""
    global _active_job_machine
    if _active_job_machine:
        _active_job_machine.set_export_destination(path)


def set_intro_mode(mode: str, selected_id: str = "", context: list = None):
    """Définit le mode intro pour le job actif."""
    global _active_job_machine
    if _active_job_machine:
        _active_job_machine.set_intro_mode(mode, selected_id, context)


def set_script_review_waiting(message: str = "Scripts générés — en attente de validation", pct: int = 70, project_id: str = ""):
    """
    Met l'état global en attente de revue script (pour Shorts qui n'utilisent pas JobStateMachine).
    Cela permet au frontend de détecter le checkpoint via d.job_state et d.attente_humaine.
    """
    with _lock:
        _etat["job_state"] = "WAITING_FOR_SCRIPT_REVIEW"
        _etat["attente_humaine"] = True
        _etat["message"] = message
        _etat["pct"] = pct
        _etat["detail"] = "Ouvre l'onglet Edition pour revoir les scripts puis valide"
        if project_id:
            _etat["project_id"] = project_id
    _persist_snapshot()


def get_active_job_machine() -> JobStateMachine:
    """Retourne le JobStateMachine actif (pour modules qui en ont besoin)."""
    return _active_job_machine


def set_active_job_machine(job_machine: JobStateMachine):
    """Remplace le JobStateMachine actif (utilisé quand le pipeline crée son propre JSM après progress_init)."""
    global _active_job_machine
    _active_job_machine = job_machine
    # Synchroniser immédiatement l'état global
    if job_machine:
        _sync_from_job_machine()
    _persist_snapshot()


def charger_jobs_recuperables() -> list:
    """Retourne la liste des jobs récupérables au démarrage."""
    if lister_jobs_recuperables:
        return lister_jobs_recuperables()
    return []


def reprendre_job(project_id: str, project_type: str) -> JobStateMachine:
    """Reprend un job existant."""
    from modules.automation.job_state import reprendre_job as _reprendre
    return _reprendre(project_id, project_type)
