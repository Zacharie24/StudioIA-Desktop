# -*- coding: utf-8 -*-
"""
modules/automation/job_state.py — Machine à états unifiée pour les jobs de génération.

États (JobState) :
  CRÉATION → FILE_D'ATTENTE → GÉNÉRATION → SCRIPT_PR��T
                                    ��
                              EN_ATTENTE_REVUE_SCRIPT (optionnel)
                                    ��
                              SCRIPT_APPROUVÉ → VOIX_EN_GÉNÉRATION → MÉDIAS_EN_GÉNÉRATION
                                    → ASSEMBLAGE → EXPORT → TERMINÉ

États d'erreur : ÉCHOUÉ, INTERROMPU, ANNULÉ, PARTIEL, RÉCUPÉRABLE

Persistance : fichier .job_state.json à la racine du projet (à côté de project.json/plan.json)
Reprise auto au démarrage backend via PipelineAutomation.reprendre_tous_jobs()
"""

from enum import Enum
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
import json
import threading
try:
    import fcntl
except ImportError:
    fcntl = None  # Windows : pas de fcntl

import os
import sys
import shutil

# Import robuste pour core.paths
try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(_rac))
    from core import paths


def atomic_write_json(path: str | Path, data) -> None:
    """Écrit un JSON critique sans jamais laisser un fichier partiel."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, destination)


class JobState(Enum):
    """États possibles d'un job de génération."""
    CREE = "CREATED"
    EN_FILE_ATTENTE = "QUEUED"
    EN_GENERATION = "GENERATING"
    SCRIPT_PRET = "SCRIPT_READY"
    EN_ATTENTE_REVUE_SCRIPT = "WAITING_FOR_SCRIPT_REVIEW"
    SCRIPT_APPROUVE = "SCRIPT_APPROVED"
    VOIX_EN_GENERATION = "VOICE_GENERATING"
    MEDIAS_EN_GENERATION = "MEDIA_GENERATING"
    ASSEMBLAGE = "ASSEMBLING"
    EXPORT = "EXPORTING"
    TERMINE = "COMPLETED"

    # États d'erreur / terminaux
    ECHEC = "FAILED"
    INTERROMPU = "INTERRUPTED"
    ANNULE = "CANCELLED"      # Arrêt volontaire utilisateur - peut reprendre
    ARRETE = "STOPPED"        # Arrêt système/urgence - peut reprendre
    PARTIEL = "PARTIAL"
    RECUPERABLE = "RECOVERABLE"

    @property
    def est_terminal(self) -> bool:
        return self in (
            JobState.TERMINE, JobState.ECHEC,
            JobState.ANNULE, JobState.ARRETE, JobState.PARTIEL
        )

    @property
    def est_recuperable(self) -> bool:
        return self in (JobState.RECUPERABLE, JobState.PARTIEL, JobState.EN_ATTENTE_REVUE_SCRIPT,
                        JobState.ANNULE, JobState.ARRETE)

    @property
    def est_arret_volontaire(self) -> bool:
        """Retourne True si l'état est un arrêt volontaire (pas un échec)"""
        return self in (JobState.ANNULE, JobState.ARRETE)

    @property
    def pourcentage_approx(self) -> int:
        """Pourcentage approximatif pour affichage UI."""
        mapping = {
            JobState.CREE: 0,
            JobState.EN_FILE_ATTENTE: 2,
            JobState.EN_GENERATION: 5,
            JobState.SCRIPT_PRET: 25,
            JobState.EN_ATTENTE_REVUE_SCRIPT: 30,
            JobState.SCRIPT_APPROUVE: 35,
            JobState.VOIX_EN_GENERATION: 45,
            JobState.MEDIAS_EN_GENERATION: 65,
            JobState.ASSEMBLAGE: 80,
            JobState.EXPORT: 90,
            JobState.TERMINE: 100,
            JobState.ECHEC: 0,
            JobState.INTERROMPU: 0,
            JobState.ANNULE: 0,
            JobState.PARTIEL: 50,
            JobState.RECUPERABLE: 50,
        }
        return mapping.get(self, 0)


# Contrat persistant, granulaire et indépendant du pipeline historique.
# JobStateMachine reste utilisé par l'application; JobStateStore sert aux
# validations/reprises fichier par fichier et fournit le contrat P0 commun.
class JobStatus(Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"
    RECOVERABLE = "RECOVERABLE"
    COMPLETED = "COMPLETED"


class StepStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobCancelled(RuntimeError):
    """Levée avant toute nouvelle opération lorsqu'un arrêt a été demandé."""


@dataclass
class StepState:
    status: str = StepStatus.PENDING.value
    current_file: str = ""
    last_success: str = ""
    error: str = ""
    attempts: int = 0
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())


@dataclass
class StoredJobState:
    job_id: str
    status: str = JobStatus.QUEUED.value
    current_step: str = ""
    error: str = ""
    recoverable: bool = True
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())
    steps: dict = field(default_factory=dict)


class JobStateStore:
    """État atomique par étape pour reprise, annulation et diagnostic précis."""

    DEFAULT_STEPS = ("script", "chapters", "tts", "audio", "srt", "images", "video")

    def __init__(self, project_dir: str | Path, job_id: str | None = None):
        self.project_dir = Path(project_dir)
        self.path = self.project_dir / ".job_state.json"
        self.log_path = self.project_dir / "logs" / "job.jsonl"
        self.project_dir.mkdir(parents=True, exist_ok=True)
        loaded = self._load()
        if loaded is None:
            self.state = StoredJobState(job_id=job_id or f"job_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}")
            self.state.steps = {name: StepState() for name in self.DEFAULT_STEPS}
            self._save()
        else:
            self.state = loaded

    def _load(self):
        if not self.path.exists():
            return None
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
            steps = {name: StepState(**value) for name, value in raw.get("steps", {}).items()}
            for name in self.DEFAULT_STEPS:
                steps.setdefault(name, StepState())
            raw["steps"] = steps
            return StoredJobState(**raw)
        except (json.JSONDecodeError, TypeError, ValueError):
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            preserved = self.project_dir / f".job_state.corrupt.{stamp}.json"
            shutil.copy2(self.path, preserved)
            state = StoredJobState(
                job_id=f"job_recovered_{stamp}",
                status=JobStatus.RECOVERABLE.value,
                error=f"Etat JSON corrompu conserve dans {preserved.name}",
            )
            state.steps = {name: StepState() for name in self.DEFAULT_STEPS}
            return state

    def _save(self):
        self.state.updated_at = datetime.now().isoformat()
        payload = asdict(self.state)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, self.path)

    def _log(self, event: str, **context):
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        record = {"date": datetime.now().isoformat(), "job_id": self.state.job_id, "event": event, **context}
        with open(self.log_path, "a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _step(self, name: str) -> StepState:
        if name not in self.state.steps:
            self.state.steps[name] = StepState()
        return self.state.steps[name]

    def start_step(self, name: str, current_file: str = ""):
        if self.state.status == JobStatus.CANCEL_REQUESTED.value:
            raise JobCancelled("Annulation demandee; aucune nouvelle tache ne peut demarrer")
        step = self._step(name)
        step.status = StepStatus.RUNNING.value
        step.current_file = current_file
        step.attempts += 1
        step.error = ""
        step.updated_at = datetime.now().isoformat()
        self.state.status = JobStatus.RUNNING.value
        self.state.current_step = name
        self._save()
        self._log("step_started", step=name, file=current_file, attempt=step.attempts)

    def finish_step(self, name: str, current_file: str = ""):
        step = self._step(name)
        step.status = StepStatus.COMPLETED.value
        step.last_success = current_file or step.current_file
        step.current_file = ""
        step.error = ""
        step.updated_at = datetime.now().isoformat()
        self._save()
        self._log("step_completed", step=name, file=step.last_success, attempt=step.attempts)

    def fail_step(self, name: str, error: str, recoverable: bool = True):
        step = self._step(name)
        step.status = StepStatus.FAILED.value
        step.error = error
        step.updated_at = datetime.now().isoformat()
        self.state.status = JobStatus.RECOVERABLE.value if recoverable else JobStatus.FAILED.value
        self.state.error = error
        self.state.recoverable = recoverable
        self._save()
        self._log("step_failed", step=name, file=step.current_file, error=error, attempt=step.attempts)

    def request_cancel(self):
        self.state.status = JobStatus.CANCEL_REQUESTED.value
        self._save()
        self._log("cancel_requested", step=self.state.current_step)

    def resume(self):
        if self.state.status not in (JobStatus.RECOVERABLE.value, JobStatus.FAILED.value,
                                     JobStatus.CANCELLED.value, JobStatus.PAUSED.value):
            return False
        self.state.status = JobStatus.QUEUED.value
        self.state.error = ""
        self._save()
        self._log("resumed", step=self.state.current_step)
        return True

    def complete(self):
        incomplete = [name for name, step in self.state.steps.items()
                      if step.status != StepStatus.COMPLETED.value]
        if incomplete:
            raise RuntimeError("Etapes non validees: " + ", ".join(incomplete))
        self.state.status = JobStatus.COMPLETED.value
        self.state.current_step = ""
        self._save()
        self._log("completed")


# ============================================================
# STUCK DETECTION (arrêt détecté à 84%)
# ============================================================

STUCK_THRESHOLD_PCT = 84          # Seuil % au-delà duquel on suspecte un blocage
STUCK_TIMEOUT_SECONDS = 300       # 5 min sans progression => considéré bloqué

# États où le blocage est possible (phases longues / I/O)
STUCK_SUSPECT_STATES = (
    JobState.MEDIAS_EN_GENERATION,
    JobState.ASSEMBLAGE,
    JobState.VOIX_EN_GENERATION,
    JobState.EXPORT,
)


def detect_stuck(job_machine: "JobStateMachine") -> bool:
    """
    Détecte si un job est bloqué (plus de progression depuis STUCK_TIMEOUT_SECONDS).

    Un job est "stuck" si :
    - Son état est dans STUCK_SUSPECT_STATES
    - Son % est >= STUCK_THRESHOLD_PCT
    - updated_at est plus vieux que STUCK_TIMEOUT_SECONDS

    Returns:
        True si bloqué, False sinon
    """
    try:
        data = job_machine.data
        if data.state not in STUCK_SUSPECT_STATES:
            return False
        if (data.progress_pct or 0) < STUCK_THRESHOLD_PCT:
            return False
        last_update = datetime.fromisoformat(data.updated_at)
        elapsed = (datetime.now() - last_update).total_seconds()
        return elapsed > STUCK_TIMEOUT_SECONDS
    except Exception:
        return False


@dataclass
class JobStateData:
    """Données persistées d'un job."""
    job_id: str
    project_id: str
    project_type: str  # "short" | "long_video"
    state: JobState = JobState.CREE
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())
    export_destination: str = ""  # chemin custom, vide = défaut (dossier projet)
    intro_mode: str = "none"      # "human_selected" | "ai_generated" | "libre" | "none"
    intro_selected_id: str = ""
    intro_context: list = field(default_factory=list)
    current_stage: str = ""
    progress_pct: int = 0
    progress_message: str = ""
    progress_detail: str = ""
    error: str = ""
    error_stage: str = ""
    error_exception: str = ""
    error_context: dict = field(default_factory=dict)
    error_recoverable: bool = False
    result: dict = field(default_factory=dict)
    steps: list = field(default_factory=list)  # liste des étapes avec statut
    retry_count: int = 0  # compteur tentatives auto-repair pour backoff exponentiel

    def to_dict(self) -> dict:
        d = asdict(self)
        d["state"] = self.state.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "JobStateData":
        d = d.copy()
        d["state"] = JobState(d["state"])
        return cls(**d)


class JobStateMachine:
    """
    Machine à états thread-safe pour un job.
    Gère les transitions valides, la persistance, et la reprise.
    """

    # Transitions autorisées : état_actuel -> liste états suivants valides
    # Note: les transitions idempotentes (même état vers même état) sont gérées
    # explicitement dans transitionner() pour permettre les mises à jour de progrès
    TRANSITIONS = {
        JobState.CREE: [JobState.EN_FILE_ATTENTE, JobState.ANNULE, JobState.ARRETE, JobState.RECUPERABLE],
        JobState.EN_FILE_ATTENTE: [JobState.EN_GENERATION, JobState.ANNULE, JobState.ARRETE, JobState.RECUPERABLE],
        JobState.EN_GENERATION: [
            JobState.SCRIPT_PRET, JobState.ECHEC, JobState.INTERROMPU,
            JobState.EN_ATTENTE_REVUE_SCRIPT, JobState.RECUPERABLE, JobState.ANNULE, JobState.ARRETE
        ],
        JobState.SCRIPT_PRET: [
            JobState.VOIX_EN_GENERATION, JobState.EN_ATTENTE_REVUE_SCRIPT,
            JobState.SCRIPT_APPROUVE, JobState.ECHEC, JobState.INTERROMPU,
            JobState.RECUPERABLE, JobState.PARTIEL, JobState.ANNULE, JobState.ARRETE
        ],
        JobState.EN_ATTENTE_REVUE_SCRIPT: [
            JobState.SCRIPT_APPROUVE, JobState.ANNULE, JobState.ARRETE, JobState.INTERROMPU
        ],
        JobState.SCRIPT_APPROUVE: [
            JobState.VOIX_EN_GENERATION, JobState.ECHEC, JobState.INTERROMPU, JobState.ANNULE, JobState.ARRETE
        ],
        JobState.VOIX_EN_GENERATION: [
            JobState.MEDIAS_EN_GENERATION, JobState.ECHEC, JobState.INTERROMPU,
            JobState.RECUPERABLE, JobState.ANNULE, JobState.ARRETE
        ],
        JobState.MEDIAS_EN_GENERATION: [
            JobState.ASSEMBLAGE, JobState.EXPORT, JobState.ECHEC, JobState.INTERROMPU,
            JobState.RECUPERABLE, JobState.ANNULE, JobState.ARRETE
        ],
        JobState.ASSEMBLAGE: [
            JobState.EXPORT, JobState.ECHEC, JobState.INTERROMPU,
            JobState.RECUPERABLE, JobState.ANNULE, JobState.ARRETE
        ],
        JobState.EXPORT: [
            JobState.TERMINE, JobState.ECHEC, JobState.PARTIEL,
            JobState.RECUPERABLE, JobState.ANNULE, JobState.ARRETE
        ],
        # États terminaux : pas de transition sortante (sauf idempotente)
        JobState.TERMINE: [],
        JobState.ECHEC: [JobState.RECUPERABLE],
        JobState.INTERROMPU: [JobState.RECUPERABLE, JobState.EN_FILE_ATTENTE],
        JobState.ANNULE: [JobState.EN_FILE_ATTENTE, JobState.ARRETE],
        JobState.ARRETE: [JobState.EN_FILE_ATTENTE, JobState.ANNULE],
        JobState.PARTIEL: [JobState.RECUPERABLE, JobState.EN_FILE_ATTENTE],
        # RECUPERABLE peut reprendre vers n'importe quel état d'exécution intermédiaire
        JobState.RECUPERABLE: [
            JobState.EN_FILE_ATTENTE, JobState.ANNULE, JobState.ARRETE,
            JobState.EN_GENERATION, JobState.VOIX_EN_GENERATION,
            JobState.MEDIAS_EN_GENERATION, JobState.ASSEMBLAGE, JobState.EXPORT
        ],
        # ASSEMBLAGE peut aussi revenir vers MEDIAS_EN_GENERATION pour reprise partielle
        JobState.ASSEMBLAGE: [
            JobState.EXPORT, JobState.ECHEC, JobState.INTERROMPU,
            JobState.RECUPERABLE, JobState.MEDIAS_EN_GENERATION
        ],
    }

    def __init__(self, project_id: str, project_type: str, job_id: str = None, project_dir: str | Path = None):
        self.project_id = project_id
        self.project_type = project_type  # "short" | "long_video"
        self._job_id = job_id or f"job_{project_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        self._lock = threading.RLock()
        self._project_dir = Path(project_dir) if project_dir else None
        self._data = JobStateData(
            job_id=self._job_id,
            project_id=project_id,
            project_type=project_type
        )
        self._state_file = self._get_state_file_path()
        self._load_if_exists()

    def _get_state_file_path(self) -> Path:
        """Chemin du fichier .job_state.json à la racine du projet."""
        project_dir = self._project_dir or (paths.PROJECTS_DIR / self.project_id)
        return project_dir / ".job_state.json"

    def _acquire_lock(self):
        """Verrou fichier pour éviter concurrence (multi-processus). Cross-platform: msvcrt on Windows, fcntl on Unix."""
        lock_path = self._state_file.with_suffix(".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_fd = open(lock_path, "w")
        if os.name == 'nt':
            try:
                import msvcrt
                msvcrt.locking(self._lock_fd.fileno(), msvcrt.LK_NBLCK, 1)
            except (IOError, OSError, ImportError):
                pass
        elif fcntl:
            try:
                fcntl.flock(self._lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (IOError, OSError):
                pass

    def _release_lock(self):
        if os.name == 'nt':
            try:
                import msvcrt
                if hasattr(self, '_lock_fd') and self._lock_fd:
                    msvcrt.locking(self._lock_fd.fileno(), msvcrt.LK_UNLCK, 1)
            except (IOError, OSError, AttributeError, ImportError):
                pass
        elif fcntl:
            try:
                if hasattr(self, '_lock_fd') and self._lock_fd:
                    fcntl.flock(self._lock_fd.fileno(), fcntl.LOCK_UN)
            except (IOError, OSError, AttributeError):
                pass
        try:
            if hasattr(self, '_lock_fd') and self._lock_fd:
                self._lock_fd.close()
        except Exception:
            pass

    def _save(self):
        """Sauvegarde atomique du state."""
        with self._lock:
            self._acquire_lock()
            try:
                self._data.updated_at = datetime.now().isoformat()
                self._state_file.parent.mkdir(parents=True, exist_ok=True)
                # Écriture atomique : fichier temp + rename
                tmp = self._state_file.with_suffix(".tmp")
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self._data.to_dict(), f, ensure_ascii=False, indent=2)
                tmp.replace(self._state_file)
            finally:
                self._release_lock()

    def _load_if_exists(self):
        """Charge le state existant si présent."""
        if self._state_file.exists():
            self._acquire_lock()
            try:
                with open(self._state_file, "r", encoding="utf-8-sig") as f:
                    d = json.load(f)
                self._data = JobStateData.from_dict(d)
            except json.JSONDecodeError as e:
                # Log corruption pour diagnostics futurs
                import logging
                logging.getLogger("JOB_STATE").warning(
                    f"Corrupted .job_state.json for {self.project_id}: "
                    f"line {e.lineno}, col {e.colno}, pos {e.pos}. Resetting."
                )
            except Exception:
                pass
            finally:
                self._release_lock()

    # --- Propriétés lecture ---

    @property
    def job_id(self) -> str:
        with self._lock:
            return self._data.job_id

    @property
    def state(self) -> JobState:
        with self._lock:
            return self._data.state

    @property
    def data(self) -> JobStateData:
        with self._lock:
            return self._data

    def get_progress_dict(self) -> dict:
        """Format compatible avec progress.py / API /api/automation/progress."""
        with self._lock:
            return {
                "en_cours": not self._data.state.est_terminal,
                "etape": self._data.current_stage or self._data.state.value,
                "message": self._data.progress_message,
                "pct": self._data.progress_pct or self._data.state.pourcentage_approx,
                "detail": self._data.progress_detail,
                "etapes": self._data.steps,
                "erreur": self._data.error or None,
                "resultat": self._data.result or None,
                "attente_humaine": self._data.state == JobState.EN_ATTENTE_REVUE_SCRIPT,
                "job_state": self._data.state.value,
                "job_id": self._data.job_id,
                "project_id": self._data.project_id,
                "project_type": self._data.project_type,
            }

    # --- Transitions ---

    def transitionner(self, nouvel_etat: JobState, message: str = "", detail: str = "",
                      pct: int = None, stage: str = "", error: str = "",
                      error_exception: str = "", error_context: dict = None,
                      recoverable: bool = False, result: dict = None) -> bool:
        """
        Effectue une transition d'état si valide.
        Retourne True si transition acceptée, False si invalide.

        Gère les transitions idempotentes (même état -> même état) pour permettre
        les mises à jour de progrès sans changer d'état.
        """
        with self._lock:
            actuel = self._data.state

            # Transition idempotente (même état) : autorisée pour mise à jour progrès
            if nouvel_etat == actuel:
                if message:
                    self._data.progress_message = message
                if detail:
                    self._data.progress_detail = detail
                if pct is not None:
                    self._data.progress_pct = max(0, min(100, pct))
                if stage:
                    self._data.current_stage = stage
                    self._upsert_step(stage, message or actuel.value, pct or self._data.progress_pct, "en_cours")
                if error:
                    self._data.error = error
                    self._data.error_stage = stage or actuel.value
                    self._data.error_exception = error_exception
                    self._data.error_context = error_context or {}
                if recoverable:
                    self._data.error_recoverable = True
                if result:
                    self._data.result = result
                self._save()
                return True

            # Transition normale
            if nouvel_etat not in self.TRANSITIONS.get(actuel, []):
                # Transition invalide — log mais n'échoue pas (pour robustesse)
                # En production, on pourrait lever une exception
                print(f"[JOB_STATE] Transition invalide {actuel.value} -> {nouvel_etat.value} pour job {self.job_id}")
                return False

            self._data.state = nouvel_etat
            if message:
                self._data.progress_message = message
            if detail:
                self._data.progress_detail = detail
            if pct is not None:
                self._data.progress_pct = max(0, min(100, pct))
            if stage:
                self._data.current_stage = stage
                # Ajouter/mettre à jour l'étape dans la liste
                self._upsert_step(stage, message or nouvel_etat.value, pct or self._data.progress_pct, "en_cours")

            if error:
                self._data.error = error
                self._data.error_stage = stage or actuel.value
                self._data.error_exception = error_exception
                self._data.error_context = error_context or {}
            if recoverable:
                self._data.error_recoverable = True

            if result:
                self._data.result = result

            # Une reprise qui finit correctement doit effacer l'échec ancien.
            # Sinon l'interface affiche « Terminé avec erreur » alors que le
            # fichier final vient d'être validé et que le job est TERMINE.
            if nouvel_etat == JobState.TERMINE:
                self._data.error = ""
                self._data.error_stage = ""
                self._data.error_exception = ""
                self._data.error_context = {}
                self._data.error_recoverable = False

            self._save()
            return True

    def _upsert_step(self, nom: str, message: str, pct: int, statut: str):
        """Insère ou met à jour une étape dans la liste."""
        for i, e in enumerate(self._data.steps):
            if e.get("nom") == nom:
                self._data.steps[i] = {"nom": nom, "message": message, "pct": pct, "statut": statut}
                return
        self._data.steps.append({"nom": nom, "message": message, "pct": pct, "statut": statut})

    def terminer_etape(self, nom: str, statut: str = "termine", message: str = ""):
        """Marque une étape comme terminée (appelé par les modules)."""
        with self._lock:
            self._upsert_step(nom, message or nom, self._data.progress_pct, statut)
            self._save()

    # --- Raccourcis transitions courantes ---

    def demarrer(self, message: str = "Démarrage du job..."):
        return self.transitionner(JobState.EN_FILE_ATTENTE, message, pct=2, stage="demarrage")

    def commencer_generation(self, message: str = "Génération en cours..."):
        return self.transitionner(JobState.EN_GENERATION, message, pct=5, stage="generation")

    def script_pret(self, message: str = "Script généré", avec_revue: bool = False):
        if avec_revue:
            return self.transitionner(JobState.EN_ATTENTE_REVUE_SCRIPT, message, pct=30, stage="script_review")
        return self.transitionner(JobState.SCRIPT_PRET, message, pct=25, stage="script")

    def script_approuve(self, message: str = "Script validé — poursuite"):
        return self.transitionner(JobState.SCRIPT_APPROUVE, message, pct=35, stage="script_approved")

    def voix_generation(self, message: str = "Génération des voix..."):
        return self.transitionner(JobState.VOIX_EN_GENERATION, message, pct=45, stage="audio")

    def medias_generation(self, message: str = "Génération médias (images, musique)..."):
        return self.transitionner(JobState.MEDIAS_EN_GENERATION, message, pct=65, stage="medias")

    def assemblage(self, message: str = "Assemblage vidéo..."):
        return self.transitionner(JobState.ASSEMBLAGE, message, pct=80, stage="video")

    def export(self, message: str = "Export final..."):
        return self.transitionner(JobState.EXPORT, message, pct=90, stage="export")

    def terminer(self, message: str = "Job terminé avec succès", result: dict = None):
        return self.transitionner(JobState.TERMINE, message, pct=100, stage="fini", result=result)

    def echouer(self, error: str, stage: str = "", exception: str = "", context: dict = None,
                recoverable: bool = False, message: str = ""):
        etat = JobState.RECUPERABLE if recoverable else JobState.ECHEC
        return self.transitionner(
            etat, message or f"Erreur: {error}", pct=self._data.progress_pct,
            stage=stage, error=error, error_exception=exception,
            error_context=context, recoverable=recoverable
        )

    def interrompre(self, message: str = "Job interrompu"):
        return self.transitionner(JobState.INTERROMPU, message, pct=self._data.progress_pct)

    def annuler(self, message: str = "Job annulé"):
        return self.transitionner(JobState.ANNULE, message, pct=0)

    def arreter(self, message: str = "Job arrêté"):
        """Arrêt système/urgence - différent d'annulation utilisateur"""
        return self.transitionner(JobState.ARRETE, message, pct=self._data.progress_pct)

    def partiel(self, message: str = "Job partiellement complété", result: dict = None):
        return self.transitionner(JobState.PARTIEL, message, pct=50, result=result)

    def marquer_recuperable(self, message: str = "Job récupérable"):
        return self.transitionner(JobState.RECUPERABLE, message, pct=self._data.progress_pct)

    # --- Configuration job ---

    def set_export_destination(self, path: str):
        with self._lock:
            self._data.export_destination = path
            self._save()

    def set_intro_mode(self, mode: str, selected_id: str = "", context: list = None):
        """Mode: human_selected | ai_generated | none"""
        with self._lock:
            self._data.intro_mode = mode
            self._data.intro_selected_id = selected_id
            self._data.intro_context = context or []
            self._save()


def charger_job_state(project_id: str, project_type: str) -> JobStateMachine:
    """Factory pour charger/créer un JobStateMachine pour un projet."""
    return JobStateMachine(project_id, project_type)


def lister_jobs_recuperables() -> list:
    """Liste tous les jobs en état RÉCUPÉRABLE ou PARTIEL ou EN_ATTENTE_REVUE_SCRIPT au démarrage.
    Utilise un verrou fichier partagé (msvcrt sur Windows, fcntl sur Unix) pour éviter la race condition
    avec JobStateMachine._save()."""
    jobs = []
    if not paths.PROJECTS_DIR.exists():
        return jobs
    for project_dir in paths.PROJECTS_DIR.iterdir():
        if not project_dir.is_dir():
            continue
        state_file = project_dir / ".job_state.json"
        if not state_file.exists():
            continue
        # Verrou partagé (shared lock) pour lecture concurrente
        lock_path = state_file.with_suffix(".lock")
        lock_fd = None
        try:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            lock_fd = open(lock_path, "w")
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(lock_fd.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_fd.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
            with open(state_file, "r", encoding="utf-8-sig") as f:
                d = json.load(f)
            state = JobState(d.get("state", "CREATED"))
            if state in (JobState.RECUPERABLE, JobState.PARTIEL, JobState.EN_ATTENTE_REVUE_SCRIPT,
                         JobState.INTERROMPU, JobState.EN_GENERATION, JobState.VOIX_EN_GENERATION,
                         JobState.MEDIAS_EN_GENERATION, JobState.ASSEMBLAGE, JobState.EXPORT):
                jobs.append({
                    "project_id": d.get("project_id"),
                    "project_type": d.get("project_type"),
                    "job_id": d.get("job_id"),
                    "state": state.value,
                    "progress_pct": d.get("progress_pct", 0),
                    "updated_at": d.get("updated_at"),
                    "error": d.get("error", ""),
                    "error_recoverable": d.get("error_recoverable", False),
                })
        except (IOError, OSError, json.JSONDecodeError, ImportError):
            # Si on ne peut pas verrouiller ou lire, on ignore ce projet
            continue
        finally:
            if lock_fd:
                try:
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(lock_fd.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
                except Exception:
                    pass
                try:
                    lock_fd.close()
                except Exception:
                    pass
    return jobs


def reprendre_job(project_id: str, project_type: str, project_dir: Path = None) -> JobStateMachine:
    """Reprend un job existant depuis son fichier d'état.

    Comportement : remet le job en EN_FILE_ATTENTE pour reprise depuis le début
    du pipeline. Le pipeline redémarrera toutes les étapes (idempotentes grâce
    aux vérifications de fichiers existants).
    """
    job = JobStateMachine(project_id, project_type, project_dir=project_dir)
    if job.state in (JobState.EN_GENERATION, JobState.VOIX_EN_GENERATION,
                     JobState.MEDIAS_EN_GENERATION, JobState.ASSEMBLAGE, JobState.EXPORT,
                     JobState.RECUPERABLE, JobState.PARTIEL, JobState.INTERROMPU):
        # D'abord passer par RECUPERABLE (transition valide depuis états d'exécution)
        job.transitionner(JobState.RECUPERABLE, "Reprise après redémarrage", pct=job.data.progress_pct)
        # Puis en file d'attente (transition valide depuis RECUPERABLE)
        job.transitionner(JobState.EN_FILE_ATTENTE, "En attente de reprise", pct=job.data.progress_pct)
    elif job.state == JobState.EN_ATTENTE_REVUE_SCRIPT:
        # Transition directe vers EN_FILE_ATTENTE n'est pas autorisée
        # Passer par INTERROMPU puis EN_FILE_ATTENTE
        job.transitionner(JobState.INTERROMPU, "Reprise après redémarrage", pct=job.data.progress_pct)
        job.transitionner(JobState.EN_FILE_ATTENTE, "En attente de reprise", pct=job.data.progress_pct)
    elif job.state in (JobState.ANNULE, JobState.ARRETE):
        # ANNULE et ARRETE peuvent aller directement vers EN_FILE_ATTENTE
        job.transitionner(JobState.EN_FILE_ATTENTE, "Reprise après arrêt", pct=job.data.progress_pct)
    return job
