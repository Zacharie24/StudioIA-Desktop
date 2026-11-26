"""Persistent, channel-scoped experiment log for YouTube audit hypotheses.

This stores plans and observations; it does not claim causality or alter videos.
"""
import json
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

_locks_guard = threading.Lock()
_locks = {}
_ALLOWED = {
    "hypothesis", "format", "video_ids", "changed", "kept_constant",
    "launched_at", "success_metrics", "evaluation_window_days", "results",
    "limitations", "conclusion", "status",
}


def _file(audits_dir, channel_id):
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", str(channel_id or ""))
    if not safe:
        raise ValueError("channel_id requis")
    root = Path(audits_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root / f"experiments_{safe}.json"


def _lock(path):
    with _locks_guard:
        return _locks.setdefault(str(path), threading.RLock())


def _read(path):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, list) else []
    except (OSError, ValueError, TypeError):
        return []


def _write(path, rows):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(rows[-200:], ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def list_experiments(audits_dir, channel_id):
    path = _file(audits_dir, channel_id)
    with _lock(path):
        return _read(path)


def create_experiment(audits_dir, channel_id, payload):
    if not isinstance(payload, dict):
        raise ValueError("Le contenu de l’expérience doit être un objet JSON.")
    hypothesis = str(payload.get("hypothesis", "")).strip()
    if not hypothesis:
        raise ValueError("L’hypothèse est obligatoire.")
    fmt = payload.get("format")
    if fmt not in {"shorts", "longue", "live"}:
        raise ValueError("Le format doit être shorts, longue ou live.")
    try:
        days = int(payload.get("evaluation_window_days", 7))
    except (TypeError, ValueError):
        raise ValueError("La période d’évaluation doit être un nombre de jours.")
    if not 1 <= days <= 365:
        raise ValueError("La période d’évaluation doit être comprise entre 1 et 365 jours.")
    row = {key: payload[key] for key in _ALLOWED if key in payload}
    row.update({
        "id": uuid.uuid4().hex,
        "hypothesis": hypothesis[:1000],
        "format": fmt,
        "video_ids": [str(x)[:100] for x in payload.get("video_ids", []) if str(x).strip()][:100],
        "changed": [str(x)[:300] for x in payload.get("changed", [])][:30],
        "kept_constant": [str(x)[:300] for x in payload.get("kept_constant", [])][:30],
        "success_metrics": [str(x)[:100] for x in payload.get("success_metrics", [])][:20],
        "evaluation_window_days": days,
        "results": payload.get("results") if isinstance(payload.get("results"), dict) else {},
        "limitations": [str(x)[:500] for x in payload.get("limitations", [])][:30],
        "conclusion": str(payload.get("conclusion", "")).strip()[:1000],
        "status": "planned",
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    path = _file(audits_dir, channel_id)
    with _lock(path):
        rows = _read(path)
        rows.append(row)
        _write(path, rows)
    return row


def update_experiment(audits_dir, channel_id, experiment_id, payload):
    if not isinstance(payload, dict):
        raise ValueError("Le contenu de mise à jour doit être un objet JSON.")
    forbidden = set(payload) - (_ALLOWED - {"format", "video_ids", "launched_at", "success_metrics", "evaluation_window_days"})
    if forbidden:
        raise ValueError("Champs de mise à jour non pris en charge : " + ", ".join(sorted(forbidden)))
    status = payload.get("status")
    if status is not None and status not in {"planned", "running", "evaluating", "completed", "inconclusive"}:
        raise ValueError("Statut d’expérience invalide.")
    path = _file(audits_dir, channel_id)
    with _lock(path):
        rows = _read(path)
        item = next((x for x in rows if x.get("id") == experiment_id), None)
        if item is None:
            raise KeyError("Expérience introuvable.")
        for key in payload:
            item[key] = payload[key]
        item["updated_at"] = datetime.now(timezone.utc).isoformat()
        _write(path, rows)
        return item
