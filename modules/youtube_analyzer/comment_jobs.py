"""Tache reprenable pour l'analyse des commentaires YouTube.

L'interface ne reste plus suspendue pendant les appels API et Ollama : elle
demarre une tache et interroge seulement cet etat leger.
"""

import json
import os
import threading
from datetime import datetime

from modules.youtube_analyzer.comment_analyzer import ANALYSIS_DIR, analyser_comments_chaine

STATE_PATH = ANALYSIS_DIR / "comments_job.json"
_LOCK = threading.Lock()
_WORKER = None


def _atomic_write(data):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATE_PATH.with_suffix(STATE_PATH.suffix + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, STATE_PATH)


def status():
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"status": "idle", "message": "Aucune analyse en cours."}


def start(channel_id=None):
    global _WORKER
    with _LOCK:
        current = status()
        if _WORKER and _WORKER.is_alive():
            return {"ok": True, "started": False, **current}

        state = {
            "status": "queued",
            "stage": "queued",
            "current": 0,
            "total": 0,
            "message": "Analyse des commentaires mise en file…",
            "started_at": datetime.now().isoformat(),
            "updated_at": datetime.now().isoformat(),
            "error": None,
        }
        _atomic_write(state)

        def progress(update):
            with _LOCK:
                active = status()
                active.update(update or {})
                active["status"] = "running"
                active["updated_at"] = datetime.now().isoformat()
                _atomic_write(active)

        def worker():
            try:
                progress({"stage": "demarrage", "message": "Analyse démarrée."})
                result = analyser_comments_chaine(channel_id, on_progress=progress)
                with _LOCK:
                    final = status()
                    final.update({
                        "status": "completed" if result.get("ok") else "failed",
                        "stage": "termine" if result.get("ok") else "error",
                        "message": "Analyse terminée." if result.get("ok") else result.get("erreur", "Analyse échouée."),
                        "error": None if result.get("ok") else result.get("erreur"),
                        "completed_at": datetime.now().isoformat(),
                        "updated_at": datetime.now().isoformat(),
                    })
                    _atomic_write(final)
            except Exception as exc:
                with _LOCK:
                    final = status()
                    final.update({"status": "failed", "stage": "error", "message": str(exc),
                                  "error": str(exc), "updated_at": datetime.now().isoformat()})
                    _atomic_write(final)

        _WORKER = threading.Thread(target=worker, name="studioia-comments", daemon=True)
        _WORKER.start()
        return {"ok": True, "started": True, **state}
