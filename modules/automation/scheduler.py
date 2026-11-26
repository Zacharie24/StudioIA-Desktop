# -*- coding: utf-8 -*-
"""
modules/automation/scheduler.py — Planificateur nocturne persistant.

Planificateur en arrière-plan qui exécute les jobs de génération vidéo
uniquement pendant la fenêtre nocturne configurée (ex: 22:00-06:00).

Fonctionnalités :
- File de priorité (scheduled uploads > normal > repair)
- Fenêtre nocturne configurable (gère minuit)
- Persistance de la queue (survit au redémarrage)
- Exécution via subprocess détaché (CREATE_NO_WINDOW)
- Intégration auto-réparation (scanne jobs récupérables)
- CPU-aware (mode low_resource = 1 job à la fois, nice/ionice)
"""

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, time as dt_time
from pathlib import Path
from typing import Literal, Optional
from enum import Enum

# Import robuste pour core.paths
try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(_rac))
    from core import paths

try:
    from modules.config.unified_config import get_config
except ImportError:
    def get_config():
        return None

try:
    from modules.automation.job_state import lister_jobs_recuperables, JobState, JobStateMachine
except ImportError:
    lister_jobs_recuperables = None
    JobState = None
    JobStateMachine = None


# ─── Types et constantes ────────────────────────────────────────────────────

JobType = Literal["short", "long_video", "repair", "upload_only"]
JobStatus = Literal["queued", "running", "done", "failed", "cancelled"]


class SchedulerState(Enum):
    """États du scheduler."""
    STOPPED = "stopped"
    RUNNING = "running"
    PAUSED_NIGHT_WINDOW = "paused_night_window"  # Hors fenêtre nocturne
    EXECUTING_JOB = "executing_job"


# ─── ScheduledJob dataclass ─────────────────────────────────────────────────

@dataclass
class ScheduledJob:
    """Job planifié dans la queue du scheduler nocturne."""
    id: str
    type: JobType
    priority: int                    # 1=high (scheduled publish), 2=normal, 3=low (repair)
    payload: dict                    # {sujet, titre, projet_id, publish_at, ...}
    schedule: dict                   # cron-like: {"hour": 2, "minute": 30} ou "nightly"
    window_start: str = "22:00"      # Début fenêtre nocturne (configurable)
    window_end: str = "06:00"        # Fin fenêtre nocturne
    max_retries: int = 3
    retry_count: int = 0
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    status: JobStatus = "queued"
    started_at: str = ""
    finished_at: str = ""
    error: str = ""
    pid: int = 0                     # PID du processus détaché

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ScheduledJob":
        return cls(**d)

    def sort_key(self) -> tuple:
        """
        Clé de tri pour la file de priorité.
        Ordre: priority asc, scheduled_time asc, created_at asc
        """
        scheduled_time = self.payload.get("publish_at", "") or self.payload.get("scheduled_time", "")
        return (self.priority, scheduled_time, self.created_at)


# ─── Helpers fenêtre nocturne ───────────────────────────────────────────────

def parse_time_str(t: str) -> dt_time:
    """Parse 'HH:MM' en datetime.time."""
    try:
        h, m = map(int, t.split(":")[:2])
        return dt_time(h % 24, m % 60)
    except Exception:
        return dt_time(22, 0)


def is_in_night_window(now: datetime, window_start: str, window_end: str) -> bool:
    """
    Vérifie si 'now' est dans la fenêtre nocturne.
    Gère le passage minuit (ex: 22:00 - 06:00).
    """
    start = parse_time_str(window_start)
    end = parse_time_str(window_end)
    current = now.time()

    if start <= end:
        # Fenêtre simple (ex: 02:00 - 04:00)
        return start <= current <= end
    else:
        # Fenêtre traverse minuit (ex: 22:00 - 06:00)
        return current >= start or current <= end


def next_night_window_start(now: datetime, window_start: str) -> datetime:
    """Retourne le prochain début de fenêtre nocturne."""
    start = parse_time_str(window_start)
    today_start = datetime.combine(now.date(), start)
    if now >= today_start:
        # Déjà passé aujourd'hui -> demain
        from datetime import timedelta
        return today_start + timedelta(days=1)
    return today_start


# ─── Persistance queue ──────────────────────────────────────────────────────

QUEUE_FILE = paths.LOGS_DIR / "scheduler_queue.json"
QUEUE_LOCK_FILE = paths.LOGS_DIR / "scheduler_queue.lock"
PID_FILE = paths.LOGS_DIR / "scheduler.pid"


def _acquire_queue_lock():
    """Verrou fichier simple pour la queue (Windows-compatible)."""
    QUEUE_LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = open(QUEUE_LOCK_FILE, "w")
    try:
        import msvcrt
        msvcrt.locking(lock_fd.fileno(), msvcrt.LK_NBLCK, 1)
    except Exception:
        pass  # Fallback sans verrou si échec
    return lock_fd


def _release_queue_lock(lock_fd):
    try:
        import msvcrt
        msvcrt.locking(lock_fd.fileno(), msvcrt.LK_UNLCK, 1)
    except Exception:
        pass
    try:
        lock_fd.close()
    except Exception:
        pass


def save_queue(jobs: list[ScheduledJob]) -> None:
    """Sauvegarde atomique de la queue."""
    lock_fd = _acquire_queue_lock()
    try:
        QUEUE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = QUEUE_FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump([j.to_dict() for j in jobs], f, ensure_ascii=False, indent=2)
        tmp.replace(QUEUE_FILE)
    finally:
        _release_queue_lock(lock_fd)


def load_queue() -> list[ScheduledJob]:
    """Charge la queue depuis le disque."""
    if not QUEUE_FILE.exists():
        return []
    try:
        with open(QUEUE_FILE, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        return [ScheduledJob.from_dict(d) for d in data]
    except Exception:
        return []


def save_pid(pid: int) -> None:
    """Sauvegarde le PID du scheduler."""
    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(pid))


def load_pid() -> Optional[int]:
    """Charge le PID sauvegardé."""
    if not PID_FILE.exists():
        return None
    try:
        return int(PID_FILE.read_text().strip())
    except Exception:
        return None


def clear_pid() -> None:
    """Efface le fichier PID."""
    try:
        PID_FILE.unlink()
    except Exception:
        pass


# ─── NocturnalScheduler ─────────────────────────────────────────────────────

class NocturnalScheduler:
    """
    Planificateur nocturne persistant avec file de priorité.

    Usage:
        scheduler = NocturnalScheduler()
        scheduler.start()
        job_id = scheduler.add_job(ScheduledJob(...))
        scheduler.stop()
    """

    def __init__(self, config: dict = None):
        """
        Initialise le scheduler.

        Args:
            config: Dict de configuration (optionnel, utilise UnifiedConfig sinon)
        """
        self._config = config
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()  # Pour pause hors fenêtre nocturne
        self._lock = threading.RLock()
        self._queue: list[ScheduledJob] = []
        self._current_job: Optional[ScheduledJob] = None
        self._state = SchedulerState.STOPPED
        self._repair_thread: Optional[threading.Thread] = None
        self._repair_stop_event = threading.Event()

        # Charger queue persistée
        self._queue = load_queue()
        self._sort_queue()

    # ─── Configuration ──────────────────────────────────────────────────────

    def _get_cfg(self) -> dict:
        """Récupère la config effective (unifiée + overrides)."""
        if self._config:
            return self._config
        cfg_obj = get_config()
        if cfg_obj and hasattr(cfg_obj, 'pipeline'):
            p = cfg_obj.pipeline
            return {
                "nocturnal_enabled": getattr(p, 'nocturnal_enabled', False),
                "night_window_start": getattr(p, 'night_window_start', "22:00"),
                "night_window_end": getattr(p, 'night_window_end', "06:00"),
                "max_concurrent_jobs": getattr(p, 'max_concurrent_jobs', 1),
                "auto_repair_enabled": getattr(p, 'auto_repair_enabled', True),
                "auto_repair_interval_minutes": getattr(p, 'auto_repair_interval_minutes', 15),
                "max_repair_retries": getattr(p, 'max_repair_retries', 3),
                "scheduler_priority_boost_hours": getattr(p, 'scheduler_priority_boost_hours', 2),
                "low_resource": self._config.get("low_resource", False) if self._config else False,
            }
        return {
            "nocturnal_enabled": False,
            "night_window_start": "22:00",
            "night_window_end": "06:00",
            "max_concurrent_jobs": 1,
            "auto_repair_enabled": True,
            "auto_repair_interval_minutes": 15,
            "max_repair_retries": 3,
            "scheduler_priority_boost_hours": 2,
            "low_resource": False,
        }

    def _sort_queue(self) -> None:
        """Trie la queue par priorité."""
        self._queue.sort(key=lambda j: j.sort_key())

    def _apply_priority_aging(self) -> None:
        """Vieillissement de priorité : boost les jobs qui attendent longtemps."""
        cfg = self._get_cfg()
        boost_hours = cfg.get("scheduler_priority_boost_hours", 2)
        now = datetime.now()
        for job in self._queue:
            if job.status != "queued":
                continue
            created = datetime.fromisoformat(job.created_at)
            wait_hours = (now - created).total_seconds() / 3600
            if wait_hours >= boost_hours and job.priority > 1:
                job.priority = max(1, job.priority - 1)
        self._sort_queue()

    # ─── Gestion queue ──────────────────────────────────────────────────────

    def add_job(self, job: ScheduledJob) -> str:
        """Ajoute un job à la queue. Retourne l'ID du job."""
        with self._lock:
            # Générer ID si absent
            if not job.id:
                job.id = str(uuid.uuid4())[:8]
            self._queue.append(job)
            self._sort_queue()
            save_queue(self._queue)
            return job.id

    def remove_job(self, job_id: str) -> bool:
        """Supprime un job de la queue par son ID."""
        with self._lock:
            for i, job in enumerate(self._queue):
                if job.id == job_id:
                    if job.status == "running":
                        return False  # Ne pas annuler un job en cours
                    self._queue.pop(i)
                    save_queue(self._queue)
                    return True
            return False

    def get_queue(self) -> list[dict]:
        """Retourne la queue actuelle (copie pour thread-safety)."""
        with self._lock:
            return [j.to_dict() for j in self._queue]

    def get_job(self, job_id: str) -> Optional[dict]:
        """Retourne un job spécifique par ID."""
        with self._lock:
            for job in self._queue:
                if job.id == job_id:
                    return job.to_dict()
            return None

    def force_run(self, job_id: str) -> bool:
        """
        Force l'exécution immédiate d'un job (bypass fenêtre nocturne).
        Le job passe en priorité 0 et est exécuté au prochain cycle.
        """
        with self._lock:
            for job in self._queue:
                if job.id == job_id:
                    if job.status == "running":
                        return False
                    job.priority = 0  # Priorité maximale
                    job.status = "queued"
                    self._sort_queue()
                    save_queue(self._queue)
                    return True
            return False

    # ─── Cycle de vie scheduler ─────────────────────────────────────────────

    def start(self) -> None:
        """Démarre le scheduler en arrière-plan (thread détaché)."""
        with self._lock:
            if self._thread and self._thread.is_alive():
                return  # Déjà démarré

            self._stop_event.clear()
            self._pause_event.clear()
            self._thread = threading.Thread(target=self._run_loop, daemon=True, name="NocturnalScheduler")
            self._thread.start()
            save_pid(os.getpid())
            self._state = SchedulerState.RUNNING

            # Démarrer le watcher auto-réparation si activé
            cfg = self._get_cfg()
            if cfg.get("auto_repair_enabled"):
                self._start_auto_repair(cfg.get("auto_repair_interval_minutes", 15))

    def stop(self) -> None:
        """Arrête le scheduler proprement."""
        with self._lock:
            self._stop_event.set()
            self._pause_event.set()  # Réveiller si en pause
            if self._thread and self._thread.is_alive():
                self._thread.join(timeout=5)
            self._stop_auto_repair()
            clear_pid()
            self._state = SchedulerState.STOPPED
            self._current_job = None

    def _run_loop(self) -> None:
        """Boucle principale du scheduler."""
        while not self._stop_event.is_set():
            try:
                self._iteration()
            except Exception as e:
                # Log mais ne pas crasher le thread
                print(f"[SCHEDULER] Erreur boucle: {e}", file=sys.stderr)
            # Sleep court entre itérations (configurable)
            self._stop_event.wait(10)

    def _iteration(self) -> None:
        """Une itération de la boucle principale."""
        cfg = self._get_cfg()

        # Vérifier fenêtre nocturne
        now = datetime.now()
        in_window = is_in_night_window(now, cfg["night_window_start"], cfg["night_window_end"])

        if not in_window:
            # Hors fenêtre nocturne : pause
            if self._state != SchedulerState.PAUSED_NIGHT_WINDOW:
                self._state = SchedulerState.PAUSED_NIGHT_WINDOW
            next_start = next_night_window_start(now, cfg["night_window_start"])
            wait_seconds = (next_start - now).total_seconds()
            # Attendre jusqu'au début de la prochaine fenêtre (max 1h par chunk)
            self._pause_event.wait(min(wait_seconds, 3600))
            self._pause_event.clear()
            return

        # Dans la fenêtre nocturne
        if self._state == SchedulerState.PAUSED_NIGHT_WINDOW:
            self._state = SchedulerState.RUNNING

        # Appliquer vieillissement priorité
        self._apply_priority_aging()

        # Vérifier si un job est en cours (via progress global)
        if self._is_job_running():
            return  # Un job tourne déjà, attendre

        # Sur une machine CPU/IGPU, ne pas démarrer un nouveau rendu pendant
        # une saturation passagère. Le job reste en queue et le scheduler le
        # réévalue automatiquement au prochain cycle.
        try:
            from modules.automation.resource_manager import ready_to_start
            resources = ready_to_start()
            if not resources["ok"]:
                print("[SCHEDULER] Ressources occupées — job différé : " + "; ".join(resources["reasons"]))
                return
        except Exception:
            pass

        # Chercher prochain job éligible
        job = self._get_next_eligible_job()
        if not job:
            return  # Queue vide ou aucun job éligible

        # Exécuter le job
        self._execute_job(job, cfg)

    def _is_job_running(self) -> bool:
        """Vérifie si un job de génération est déjà en cours (global)."""
        try:
            from modules.automation.progress import get as progress_get
            prog = progress_get()
            return prog.get("en_cours", False)
        except Exception:
            return False

    def _get_next_eligible_job(self) -> Optional[ScheduledJob]:
        """Retourne le prochain job à exécuter (priorité, temps, fenêtre)."""
        with self._lock:
            now = datetime.now()
            for job in self._queue:
                if job.status != "queued":
                    continue
                # Vérifier si job a une heure de publication spécifique
                publish_at = job.payload.get("publish_at")
                if publish_at:
                    try:
                        pub_dt = datetime.fromisoformat(publish_at.replace("Z", "+00:00"))
                        if pub_dt > now:
                            continue  # Pas encore l'heure de publication
                    except Exception:
                        pass
                return job
            return None

    def _execute_job(self, job: ScheduledJob, cfg: dict) -> None:
        """Exécute un job via subprocess détaché."""
        with self._lock:
            job.status = "running"
            job.started_at = datetime.now().isoformat()
            self._current_job = job
            self._state = SchedulerState.EXECUTING_JOB
            save_queue(self._queue)

        try:
            # Construire commande selon type de job
            cmd = self._build_job_command(job, cfg)

            # Lancer en subprocess détaché (CREATE_NO_WINDOW sur Windows)
            creation_flags = 0
            if sys.platform == "win32":
                creation_flags = subprocess.CREATE_NO_WINDOW

            # Mode low_resource : nice/ionice (Linux) ou priorité basse (Windows)
            if cfg.get("low_resource"):
                if sys.platform != "win32":
                    cmd = ["nice", "-n", "10", "ionice", "-c", "3"] + cmd
                # Sur Windows, on pourrait utiliser priorityclass BELOW_NORMAL mais CREATE_NO_WINDOW
                # ne permet pas de combiner facilement. On laisse faire.

            proc = subprocess.Popen(
                cmd,
                creationflags=creation_flags,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

            job.pid = proc.pid
            save_queue(self._queue)

            # Attendre la fin (polling non-bloquant pour respecter stop_event)
            while proc.poll() is None:
                if self._stop_event.wait(5):
                    # Arrêt demandé : terminer le processus
                    try:
                        proc.terminate()
                        proc.wait(timeout=10)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                    break

            returncode = proc.poll()
            if returncode == 0:
                job.status = "done"
                job.error = ""
            else:
                job.status = "failed"
                job.error = f"Processus terminé avec code {returncode}"
                job.retry_count += 1
                # Persister retry_count dans le JobStateMachine du projet concerné
                self._persist_retry_count(job)
                # Re-queue si retries restants
                if job.retry_count < job.max_retries:
                    job.status = "queued"
                    job.priority = min(3, job.priority + 1)  # Baisser priorité
                    self._sort_queue()

        except Exception as e:
            job.status = "failed"
            job.error = str(e)
            job.retry_count += 1
            self._persist_retry_count(job)
            if job.retry_count < job.max_retries:
                job.status = "queued"
                job.priority = min(3, job.priority + 1)

        finally:
            job.finished_at = datetime.now().isoformat()
            with self._lock:
                self._current_job = None
                self._state = SchedulerState.RUNNING
                save_queue(self._queue)

    def _build_job_command(self, job: ScheduledJob, cfg: dict) -> list[str]:
        """Construit la commande pour exécuter un job."""
        python_exe = sys.executable

        if job.type in ("short", "long_video"):
            # Utiliser programmation.py en mode slot unique
            payload = job.payload
            cmd = [
                python_exe,
                "-m", "modules.automation.programmation",
                "--run-slot",
                "--slot-type", job.type,
                "--sujet", payload.get("sujet", ""),
                "--titre", payload.get("titre", ""),
            ]
            if payload.get("projet_id"):
                cmd.extend(["--projet-id", payload["projet_id"]])
            if payload.get("publish_at"):
                cmd.extend(["--publish-at", payload["publish_at"]])
            if payload.get("export_destination"):
                cmd.extend(["--export-dest", payload["export_destination"]])
            if payload.get("intro_mode"):
                cmd.extend(["--intro-mode", payload["intro_mode"]])
            if payload.get("intro_selected_id"):
                cmd.extend(["--intro-id", payload["intro_selected_id"]])
            if payload.get("intro_context"):
                cmd.extend(["--intro-context", json.dumps(payload["intro_context"])])

        elif job.type == "repair":
            # Job de réparation : reprendre un job existant
            projet_id = job.payload.get("projet_id", "")
            project_type = job.payload.get("project_type", "long_video")
            cmd = [
                python_exe,
                "-m", "modules.automation.pipeline",
                "--resume-job",
                "--projet-id", projet_id,
                "--project-type", project_type,
            ]

        elif job.type == "upload_only":
            # Upload seulement (vidéo déjà générée)
            cmd = [
                python_exe,
                "-m", "modules.youtube_analyzer.youtube_upload",
                "--video", job.payload.get("video_path", ""),
                "--title", job.payload.get("titre", ""),
                "--description", job.payload.get("description", ""),
                "--tags", json.dumps(job.payload.get("tags", [])),
                "--publish-at", job.payload.get("publish_at", ""),
            ]

        else:
            cmd = [python_exe, "-c", "print('Type job inconnu')"]

        return cmd

    # ─── Auto-réparation ────────────────────────────────────────────────────

    def _start_auto_repair(self, interval_minutes: int) -> None:
        """Démarre le thread auto-réparation."""
        if self._repair_thread and self._repair_thread.is_alive():
            return
        self._repair_stop_event.clear()
        self._repair_thread = threading.Thread(
            target=self._auto_repair_loop,
            args=(interval_minutes,),
            daemon=True,
            name="AutoRepairWatcher"
        )
        self._repair_thread.start()

    def _stop_auto_repair(self) -> None:
        """Arrête le thread auto-réparation."""
        self._repair_stop_event.set()
        if self._repair_thread and self._repair_thread.is_alive():
            self._repair_thread.join(timeout=5)

    def _auto_repair_loop(self, interval_minutes: int) -> None:
        """Boucle de surveillance auto-réparation."""
        while not self._repair_stop_event.wait(interval_minutes * 60):
            try:
                self.scan_and_repair()
            except Exception as e:
                print(f"[AUTO_REPAIR] Erreur scan: {e}", file=sys.stderr)

    def scan_and_repair(self) -> list[str]:
        """
        Scanne les jobs récupérables et les re-queue en réparation.
        Retourne la liste des job_ids créés.
        """
        if not lister_jobs_recuperables:
            return []

        cfg = self._get_cfg()
        max_retries = cfg.get("max_repair_retries", 3)
        repaired = []

        for job_info in lister_jobs_recuperables():
            project_id = job_info.get("project_id")
            project_type = job_info.get("project_type", "long_video")
            state = job_info.get("state", "")
            error = job_info.get("error", "")
            error_recoverable = job_info.get("error_recoverable", False)

            if not error_recoverable:
                continue  # Pas récupérable

            # Vérifier si déjà en queue pour réparation
            already_queued = any(
                j.type == "repair" and j.payload.get("projet_id") == project_id
                for j in self._queue
            )
            if already_queued:
                continue

            # Lire retry_count depuis le JobStateMachine pour backoff exponentiel persistant
            retry_count = 0
            try:
                job_machine = JobStateMachine(project_id, project_type)
                retry_count = job_machine.data.retry_count
            except Exception:
                pass
            backoff_minutes = self._calculate_backoff(retry_count)

            # Incrémenter et sauvegarder retry_count dans JobStateMachine
            try:
                job_machine = JobStateMachine(project_id, project_type)
                job_machine._data.retry_count = retry_count + 1
                job_machine._save()
            except Exception:
                pass

            # Créer job de réparation
            repair_job = ScheduledJob(
                id="",
                type="repair",
                priority=3,  # Priorité basse
                payload={
                    "projet_id": project_id,
                    "project_type": project_type,
                    "original_error": error,
                    "original_state": state,
                    "retry_count": retry_count + 1,
                    "backoff_minutes": backoff_minutes,
                },
                schedule={"type": "repair", "backoff_minutes": backoff_minutes},
                max_retries=max_retries,
            )
            job_id = self.add_job(repair_job)
            repaired.append(job_id)
            print(f"[AUTO_REPAIR] Job réparation créé: {job_id} pour {project_id} (backoff {backoff_minutes}min, retry {retry_count + 1})")

        return repaired

    def _persist_retry_count(self, job: ScheduledJob) -> None:
        """
        Persiste le compteur de retries dans le JobStateMachine du projet.
        Permet le backoff exponentiel persistant entre redémarrages.
        """
        try:
            project_id = job.payload.get("projet_id", "")
            project_type = job.payload.get("project_type", "long_video")
            if not project_id:
                return
            job_machine = JobStateMachine(project_id, project_type)
            job_machine._data.retry_count = job.retry_count
            job_machine._save()
        except Exception:
            pass

    def _calculate_backoff(self, retry_count: int) -> int:
        """Calcule le backoff exponentiel en minutes."""
        # retry 0 = immédiat (0), retry 1 = 30min, retry 2 = 2h, retry 3 = 8h
        if retry_count <= 0:
            return 0
        elif retry_count == 1:
            return 30
        elif retry_count == 2:
            return 120
        else:
            return 480

    def get_repair_history(self) -> list:
        """Retourne l'historique des réparations (à implémenter: lecture log)."""
        log_file = paths.LOGS_DIR / "auto_repair.log"
        if not log_file.exists():
            return []
        try:
            lines = log_file.read_text(encoding="utf-8").strip().split("\n")
            return [{"line": l} for l in lines[-50:]]  # Dernières 50 lignes
        except Exception:
            return []

    # ─── Status & Monitoring ────────────────────────────────────────────────

    def get_status(self) -> dict:
        """Retourne l'état complet du scheduler pour le dashboard."""
        with self._lock:
            cfg = self._get_cfg()
            now = datetime.now()
            in_window = is_in_night_window(now, cfg["night_window_start"], cfg["night_window_end"])
            next_window = next_night_window_start(now, cfg["night_window_start"])

            return {
                "state": self._state.value,
                "running": self._state in (SchedulerState.RUNNING, SchedulerState.EXECUTING_JOB),
                "in_night_window": in_window,
                "night_window_start": cfg["night_window_start"],
                "night_window_end": cfg["night_window_end"],
                "next_window_start": next_window.isoformat(),
                "queue_depth": len([j for j in self._queue if j.status == "queued"]),
                "total_jobs": len(self._queue),
                "current_job": self._current_job.to_dict() if self._current_job else None,
                "auto_repair_enabled": cfg.get("auto_repair_enabled", True),
                "auto_repair_interval_minutes": cfg.get("auto_repair_interval_minutes", 15),
                "low_resource_mode": cfg.get("low_resource", False),
                "max_concurrent_jobs": cfg.get("max_concurrent_jobs", 1),
            }


# ─── Point d'entrée CLI (pour tests manuels) ────────────────────────────────

def main():
    """CLI simple pour tester le scheduler."""
    import argparse
    parser = argparse.ArgumentParser(description="Nocturnal Scheduler")
    parser.add_argument("--start", action="store_true", help="Démarrer le scheduler")
    parser.add_argument("--stop", action="store_true", help="Arrêter le scheduler")
    parser.add_argument("--status", action="store_true", help="Afficher le statut")
    parser.add_argument("--queue", action="store_true", help="Afficher la queue")
    parser.add_argument("--add-test-job", action="store_true", help="Ajouter un job de test")
    args = parser.parse_args()

    scheduler = NocturnalScheduler()

    if args.start:
        print("Démarrage scheduler...")
        scheduler.start()
        print("Scheduler démarré (Ctrl+C pour arrêter)")
        try:
            while True:
                time.sleep(60)
        except KeyboardInterrupt:
            scheduler.stop()
            print("Arrêté.")

    elif args.stop:
        scheduler.stop()
        print("Scheduler arrêté.")

    elif args.status:
        status = scheduler.get_status()
        print(json.dumps(status, ensure_ascii=False, indent=2))

    elif args.queue:
        queue = scheduler.get_queue()
        print(json.dumps(queue, ensure_ascii=False, indent=2))

    elif args.add_test_job:
        job = ScheduledJob(
            id="",
            type="short",
            priority=2,
            payload={"sujet": "Test scheduler", "titre": "Test Auto"},
            schedule={"type": "nightly"},
        )
        job_id = scheduler.add_job(job)
        print(f"Job test ajouté: {job_id}")

    else:
        parser.print_help()


if __name__ == "__main__":
    main()
