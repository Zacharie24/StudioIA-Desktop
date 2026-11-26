# -*- coding: utf-8 -*-
"""
modules/automation/auto_repair.py — Veilleur d'auto-réparation.

Surveille les jobs de génération échoués ou récupérables et les
re-planifie automatiquement avec backoff exponentiel.

- Scanne périodiquement `lister_jobs_recuperables()` depuis job_state.py
- Crée des jobs de réparation (priority 3) dans le scheduler
- Applique un backoff exponentiel (0 / 30 min / 2h / 8h)
- Circuit breaker : après max_retries, le job est marqué FAILED définitivement
- Log dans logs/auto_repair.log
"""

import json
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Optional

# Import robuste pour core.paths
try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent.parent.parent
    import sys
    sys.path.insert(0, str(_rac))
    from core import paths

try:
    from modules.automation.job_state import lister_jobs_recuperables, JobStateMachine, JobState
except ImportError:
    lister_jobs_recuperables = None
    JobStateMachine = None
    JobState = None

try:
    from modules.automation.scheduler import NocturnalScheduler, ScheduledJob
except ImportError:
    NocturnalScheduler = None
    ScheduledJob = None

try:
    from modules.config.unified_config import get_config
except ImportError:
    def get_config():
        return None


LOG_FILE = paths.LOGS_DIR / "auto_repair.log"
STATE_FILE = paths.LOGS_DIR / "auto_repair_state.json"  # compteurs retry persistés


def _log(msg):
    """Log formaté vers fichier + stdout."""
    ligne = f"[AUTO_REPAIR] {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} - {msg}"
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(ligne + "\n")
    except Exception:
        pass
    print(ligne, flush=True)


def charger_etat_repairs() -> dict:
    """Charge le compteur de retries par projet."""
    try:
        if STATE_FILE.exists():
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def sauvegarder_etat_repairs(etat: dict):
    """Sauvegarde le compteur de retries par projet."""
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(etat, f, ensure_ascii=False, indent=2)
    except Exception as e:
        _log(f"Ecriture etat impossible: {e}")


def calculer_backoff(retry_count: int) -> int:
    """Backoff exponentiel en minutes."""
    if retry_count <= 0:
        return 0
    elif retry_count == 1:
        return 30
    elif retry_count == 2:
        return 120
    else:
        return 480  # 8h


def backoff_attendu(retry_count: int, dernier_essai: str = "") -> bool:
    """
    Vérifie si le délai de backoff est écoulé pour un projet.
    - retry_count <= 0 : toujours OK (immédiat)
    - sinon : retourne True si (now - dernier_essai) >= backoff minutes
    """
    if retry_count <= 0:
        return True
    if not dernier_essai:
        return True  # Jamais essayé -> OK
    try:
        dernier = datetime.fromisoformat(dernier_essai)
        minutes_ecoulees = (datetime.now() - dernier).total_seconds() / 60
        return minutes_ecoulees >= calculer_backoff(retry_count)
    except Exception:
        return True  # Date invalide -> OK pour retry


class AutoRepairWatcher:
    """
    Veilleur d'auto-réparation en arrière-plan.

    Usage:
        scheduler = NocturnalScheduler()
        watcher = AutoRepairWatcher(scheduler)
        watcher.start(interval_minutes=15)
        ...
        watcher.stop()
    """

    def __init__(self, scheduler: NocturnalScheduler, config: dict = None):
        """
        Initialise le veilleur.

        Args:
            scheduler: Instance NocturnalScheduler (pour enqueuer les repairs)
            config: Dict de config optionnel (max_repair_retries, etc.)
        """
        self._scheduler = scheduler
        self._config = config
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._lock = threading.RLock()
        self._history: list = []  # (datetime, projet, statut, detail)

    def start(self, interval_minutes: int = 15) -> None:
        """Démarre le veilleur en thread détaché."""
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._loop,
                args=(interval_minutes,),
                daemon=True,
                name="AutoRepairWatcher"
            )
            self._thread.start()
            _log(f"Veilleur démarré (intervalle {interval_minutes} min)")

    def stop(self) -> None:
        """Arrête le veilleur."""
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        _log("Veilleur arrêté")

    def _loop(self, interval_minutes: int) -> None:
        """Boucle périodique du veilleur."""
        # Premier scan immédiat puis à intervalle régulier
        self.scan_and_repair()
        while not self._stop_event.wait(max(1, interval_minutes) * 60):
            try:
                self.scan_and_repair()
            except Exception as e:
                _log(f"Erreur scan: {traceback.format_exc()}")

    def get_max_retries(self) -> int:
        """Nombre max de retries (config unifiée > paramètre > défaut 3)."""
        if self._config and self._config.get("max_repair_retries"):
            return int(self._config["max_repair_retries"])
        cfg_obj = get_config()
        if cfg_obj and hasattr(cfg_obj, "pipeline"):
            try:
                return int(cfg_obj.pipeline.max_repair_retries)
            except Exception:
                pass
        return 3

    def scan_and_repair(self) -> list:
        """
        Scanne les jobs récupérables et enqueue des réparations.
        Retourne la liste des job_ids créés.

        Circuit breaker : après max_retries, le job est marqué FAILED
        définitivement (état dans auto_repair_state.json).
        """
        if not lister_jobs_recuperables or not self._scheduler:
            _log("Dépendances indisponibles — scan ignoré")
            return []

        max_retries = self.get_max_retries()
        etat = charger_etat_repairs()
        job_ids_crees = []

        try:
            jobs = lister_jobs_recuperables()
        except Exception as e:
            _log(f"lister_jobs_recuperables échoué: {e}")
            return []

        for info in jobs:
            projet_id = info.get("project_id", "")
            project_type = info.get("project_type", "long_video")
            state = info.get("state", "")
            erreur = info.get("error", "")
            recoverable = info.get("error_recoverable", False)

            if not projet_id:
                continue

            # Lecture du compteur de retries
            projet_etat = etat.get(projet_id, {})
            retries = int(projet_etat.get("retries", 0))
            dernier_essai = projet_etat.get("dernier_essai", "")

            # Circuit breaker : trop de retries -> FAILED définitif
            if retries >= max_retries:
                _log(f"Circuit breaker: {projet_id} marqué FAILED après {retries} retries")
                self._mark_failed_permanent(projet_id)
                etat.pop(projet_id, None)  # Purger le compteur
                sauvegarder_etat_repairs(etat)
                self._history.append((datetime.now().isoformat(), projet_id, "circuit_breaker", erreur))
                continue

            # Backoff : respecter le délai si pas encore écoulé
            if not backoff_attendu(retries, dernier_essai):
                _log(f"Backoff: {projet_id} en attente ({retries} retries, dernier essai {dernier_essai})")
                continue

            # Vérifier que le scheduler n'a pas déjà ce job en queue
            deja_en_queue = self._deja_en_queue(projet_id)
            if deja_en_queue:
                _log(f"{projet_id} déjà en file de réparation — ignoré")
                continue

            # Créer le job de réparation
            backoff_min = calculer_backoff(retries)
            job = ScheduledJob(
                id="",
                type="repair",
                priority=3,  # Priorité basse (réparations après contenu)
                payload={
                    "projet_id": projet_id,
                    "project_type": project_type,
                    "original_error": erreur,
                    "original_state": state,
                    "retry_count": retries + 1,
                    "backoff_minutes": backoff_min,
                },
                schedule={"type": "repair", "backoff_minutes": backoff_min},
                max_retries=max_retries,
            )
            try:
                job_id = self._scheduler.add_job(job)
                job_ids_crees.append(job_id)
            except Exception as e:
                _log(f"add_job échoué pour {projet_id}: {e}")
                continue

            # Incrémenter compteur et sauvegarder
            etat[projet_id] = {
                "retries": retries + 1,
                "dernier_essai": datetime.now().isoformat(),
                "last_error": erreur[:200],
                "last_job_id": job_id,
            }
            sauvegarder_etat_repairs(etat)

            _log(f"Réparation planifiée: {projet_id} ({state}) -> job {job_id} "
                 f"[retry {retries + 1}/{max_retries}, backoff {backoff_min}min]")

            self._history.append((datetime.now().isoformat(), projet_id, "planifie", erreur))

        return job_ids_crees

    def _deja_en_queue(self, projet_id: str) -> bool:
        """Vérifie si un job de réparation pour ce projet est déjà en queue."""
        try:
            queue = self._scheduler.get_queue()
            return any(
                j.get("type") == "repair"
                and j.get("payload", {}).get("projet_id") == projet_id
                and j.get("status") in ("queued", "running")
                for j in queue
            )
        except Exception:
            return False

    def _mark_failed_permanent(self, projet_id: str):
        """Marque un projet comme définitivement échoué (état terminal FAILED)."""
        try:
            jm = JobStateMachine(projet_id, "long_video")
            if jm.state.value not in ("COMPLETED", "FAILED", "CANCELLED", "PARTIAL"):
                jm.transitionner(
                    JobState.ECHEC,
                    "Échec définitif après réparations multiples (circuit breaker)",
                    error="Circuit breaker auto-repair",
                    error_recoverable=False,
                    stage="auto_repair",
                )
        except Exception as e:
            _log(f"Marquage FAILED échoué pour {projet_id}: {e}")

    def get_repair_history(self, limit: int = 50) -> list:
        """Historique des tentatives de réparation (mémoire + fichier log)."""
        # Reconstruire depuis le log
        try:
            if LOG_FILE.exists():
                lignes = LOG_FILE.read_text(encoding="utf-8").strip().split("\n")
                history = [l for l in lignes if l.strip()][-limit:]
                return history
        except Exception:
            pass
        return []


# ─── Fonctions autonomes (hors classe, pour compat API / web) ──────────────

def scanner_et_reparer(scheduler: NocturnalScheduler = None, config: dict = None) -> list:
    """
    Fonction de convenience : scan manuel + réparation (appel web API).
    Retourne la liste des job_ids créés.
    """
    if scheduler is None:
        from modules.automation.scheduler import NocturnalScheduler
        scheduler = NocturnalScheduler(config)
    watcher = AutoRepairWatcher(scheduler, config)
    return watcher.scan_and_repair()


def lancer_veilleur(interval_minutes: int = 15, config: dict = None):
    """Lance le veilleur autonome en arrière-plan (thread daemon)."""
    from modules.automation.scheduler import NocturnalScheduler
    scheduler = NocturnalScheduler(config)
    watcher = AutoRepairWatcher(scheduler, config)
    watcher.start(interval_minutes)
    return watcher, scheduler


def historique_repairs(limit: int = 50) -> list:
    """Historique des réparations récentes."""
    watcher = AutoRepairWatcher(None)
    return watcher.get_repair_history(limit)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Auto-Repair Watcher")
    parser.add_argument("--scan", action="store_true", help="Scan manuel + réparation")
    parser.add_argument("--watch", action="store_true", help="Veilleur continu (arrière-plan)")
    parser.add_argument("--interval", type=int, default=15, help="Intervalle minutes")
    parser.add_argument("--history", action="store_true", help="Afficher l'historique")
    args = parser.parse_args()

    if args.history:
        for ligne in historique_repairs():
            print(ligne)
    elif args.scan:
        crees = scanner_et_reparer()
        print(f"Scan terminé: {len(crees)} réparation(s) planifiée(s): {crees}")
    elif args.watch:
        watcher, scheduler = lancer_veilleur(args.interval)
        print(f"Veilleur actif (intervalle {args.interval} min). Ctrl+C pour arrêter.")
        try:
            while True:
                time.sleep(60)
        except KeyboardInterrupt:
            watcher.stop()
            print("Arrêté.")
    else:
        parser.print_help()