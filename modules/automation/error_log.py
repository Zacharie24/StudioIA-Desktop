# -*- coding: utf-8 -*-
"""
modules/automation/error_log.py — Logging d'erreurs structuré pour les jobs.

Chaque erreur est enregistrée avec :
  - stage: étape du pipeline (script, audio, medias, video, export, etc.)
  - timestamp: ISO 8601
  - message: message lisible
  - exception: type + traceback si dispo
  - context: dict avec infos contextuelles (project_id, job_id, config, etc.)
  - project_id: identifiant du projet
  - recoverable: bool — si l'erreur permet une reprise (ex: TTS un chapitre échoué)

Stockage :
  - Fichier global : logs/errors.jsonl (une ligne JSON par erreur)
  - Fichier projet : projects/{project_id}/logs/errors.jsonl
  - Intégré dans .job_state.json (champ error_*)
"""

import json
import threading
import traceback
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any, List
import sys

# Import robuste pour core.paths
try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(_rac))
    from core import paths


_lock = threading.Lock()


def _global_log_path() -> Path:
    """Chemin du log global d'erreurs."""
    return paths.LOGS_DIR / "errors.jsonl"


def _project_log_path(project_id: str) -> Path:
    """Chemin du log d'erreurs spécifique au projet."""
    return paths.PROJECTS_DIR / project_id / "logs" / "errors.jsonl"


def _ensure_log_dirs(project_id: str = None):
    """Crée les dossiers de logs si nécessaires."""
    paths.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    if project_id:
        (paths.PROJECTS_DIR / project_id / "logs").mkdir(parents=True, exist_ok=True)


def log_error(
    stage: str,
    message: str,
    project_id: str = "",
    job_id: str = "",
    exception: Exception = None,
    context: Dict[str, Any] = None,
    recoverable: bool = False,
    error_code: str = ""
) -> Dict[str, Any]:
    """
    Enregistre une erreur structurée.

    Args:
        stage: Étape du pipeline (ex: "script", "audio", "medias", "video", "export", "thumbnail", "upload", "intro")
        message: Message d'erreur lisible
        project_id: ID du projet concerné
        job_id: ID du job concerné
        exception: Exception Python (optionnel) — sera sérialisée avec type + traceback
        context: Dict additionnel (config, chemins, paramètres, etc.)
        recoverable: True si l'erreur ne bloque pas définitivement (ex: un chapitre TTS échoué)
        error_code: Code d'erreur court pour catégorisation (ex: "TTS_FAILED", "FFMPEG_ERROR", "OLLAMA_TIMEOUT")

    Returns:
        Dict avec l'entrée d'erreur créée (pour réponse API si besoin)
    """
    timestamp = datetime.now().isoformat()

    exc_info = ""
    exc_type = ""
    if exception:
        exc_type = type(exception).__name__
        exc_info = "".join(traceback.format_exception(type(exception), exception, exception.__traceback__))

    entry = {
        "timestamp": timestamp,
        "stage": stage,
        "message": message,
        "project_id": project_id,
        "job_id": job_id,
        "error_code": error_code,
        "exception_type": exc_type,
        "exception_traceback": exc_info,
        "context": context or {},
        "recoverable": recoverable,
    }

    # Écriture thread-safe dans les deux fichiers
    with _lock:
        _ensure_log_dirs(project_id)

        # Log global
        try:
            with open(_global_log_path(), "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as e:
            print(f"[ERROR_LOG] Échec écriture log global: {e}")

        # Log projet (si project_id fourni)
        if project_id:
            try:
                with open(_project_log_path(project_id), "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except Exception as e:
                print(f"[ERROR_LOG] Échec écriture log projet {project_id}: {e}")

    # Affichage console pour debug
    print(f"[ERROR_LOG] {timestamp} | {stage} | {project_id} | {message}")
    if exception:
        print(f"  Exception: {exc_type}")
        if context:
            print(f"  Context: {context}")

    return entry


def log_warning(
    stage: str,
    message: str,
    project_id: str = "",
    job_id: str = "",
    context: Dict[str, Any] = None
) -> Dict[str, Any]:
    """Enregistre un avertissement (non bloquant, recoverable=True)."""
    return log_error(
        stage=stage,
        message=message,
        project_id=project_id,
        job_id=job_id,
        context=context,
        recoverable=True,
        error_code="WARNING"
    )


def get_errors(
    project_id: str = None,
    stage: str = None,
    since: str = None,
    limit: int = 100,
    only_recoverable: bool = False
) -> List[Dict[str, Any]]:
    """
    Récupère les erreurs filtrées.

    Args:
        project_id: Filtrer par projet (None = global)
        stage: Filtrer par étape
        since: Timestamp ISO minimal (ex: "2026-08-13T00:00:00")
        limit: Nombre max d'entrées (plus récentes d'abord)
        only_recoverable: Ne retourner que les erreurs récupérables

    Returns:
        Liste d'entrées d'erreur (plus récentes premières)
    """
    log_path = _project_log_path(project_id) if project_id else _global_log_path()
    if not log_path.exists():
        return []

    entries = []
    try:
        with open(log_path, "r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    # Filtres
                    if stage and entry.get("stage") != stage:
                        continue
                    if since and entry.get("timestamp", "") < since:
                        continue
                    if only_recoverable and not entry.get("recoverable", False):
                        continue
                    entries.append(entry)
                except json.JSONDecodeError:
                    continue
    except Exception as e:
        print(f"[ERROR_LOG] Erreur lecture log: {e}")
        return []

    # Plus récentes d'abord, limite
    entries.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
    return entries[:limit]


def get_error_stats(project_id: str = None) -> Dict[str, Any]:
    """Statistiques d'erreurs pour un projet ou global."""
    entries = get_errors(project_id=project_id, limit=10000)
    if not entries:
        return {"total": 0, "by_stage": {}, "by_code": {}, "recoverable": 0, "latest": None}

    by_stage = {}
    by_code = {}
    recoverable = 0
    for e in entries:
        st = e.get("stage", "unknown")
        by_stage[st] = by_stage.get(st, 0) + 1
        code = e.get("error_code", "UNKNOWN")
        by_code[code] = by_code.get(code, 0) + 1
        if e.get("recoverable"):
            recoverable += 1

    return {
        "total": len(entries),
        "by_stage": by_stage,
        "by_code": by_code,
        "recoverable": recoverable,
        "latest": entries[0] if entries else None,
    }


def clear_project_errors(project_id: str) -> bool:
    """Vide le log d'erreurs d'un projet (garde le global)."""
    log_path = _project_log_path(project_id)
    if log_path.exists():
        try:
            log_path.write_text("", encoding="utf-8")
            return True
        except Exception:
            pass
    return False


# --- Helper pour intégration dans JobStateMachine ---

def log_job_error(job_machine, stage: str, message: str, exception: Exception = None,
                  context: Dict[str, Any] = None, recoverable: bool = False,
                  error_code: str = "") -> Dict[str, Any]:
    """
    Wrapper pour logger une erreur depuis un JobStateMachine.
    Remplit automatiquement project_id, job_id depuis la machine.
    """
    data = job_machine.data
    entry = log_error(
        stage=stage,
        message=message,
        project_id=data.project_id,
        job_id=data.job_id,
        exception=exception,
        context=context,
        recoverable=recoverable,
        error_code=error_code
    )
    # Aussi mettre à jour le job state
    job_machine.echouer(
        error=message,
        stage=stage,
        exception=type(exception).__name__ if exception else "",
        context=context,
        recoverable=recoverable
    )
    return entry


if __name__ == "__main__":
    # Test rapide
    print("Test error_log...")
    log_error("test", "Erreur de test", project_id="proj_test", error_code="TEST_ERROR")
    log_warning("test", "Avertissement de test", project_id="proj_test")
    try:
        raise ValueError("Valeur invalide")
    except Exception as e:
        log_error("test", "Exception capturée", project_id="proj_test", exception=e, error_code="VALUE_ERROR")

    print("Global errors:", get_errors(limit=5))
    print("Project errors:", get_errors(project_id="proj_test", limit=5))
    print("Stats:", get_error_stats(project_id="proj_test"))