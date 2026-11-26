"""Journal JSONL corrélé aux jobs, lisible par l'UI et les outils de support."""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


_lock = threading.Lock()


def log_job_event(project_dir: str | Path, *, job_id: str, project_id: str,
                  stage: str, event: str, attempt: int = 0,
                  item: str = "", error: str = "", exception: str = "",
                  extra: dict[str, Any] | None = None) -> None:
    """Ajoute un événement JSON par ligne sans exposer de secrets."""
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "job_id": job_id,
        "project_id": project_id,
        "stage": stage,
        "event": event,
        "attempt": attempt,
        "item": item,
        "error": error,
        "exception": exception,
        **(extra or {}),
    }
    path = Path(project_dir) / "logs" / "job.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
    with _lock, path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line)
        handle.flush()
