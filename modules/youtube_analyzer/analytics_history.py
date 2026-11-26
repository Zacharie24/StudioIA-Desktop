"""Small, reversible snapshots of real Analytics observations per channel."""
import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

_guard = threading.Lock()
_channel_locks = {}


def save_snapshot(audits_dir, channel_id, analytics, max_snapshots=180):
    if not isinstance(analytics, dict) or not (analytics.get("status") or {}).get("available"):
        return False
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", str(channel_id or ""))
    if not safe:
        return False
    root = Path(audits_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"analytics_history_{safe}.json"
    with _guard:
        lock = _channel_locks.setdefault(str(path), threading.RLock())
    with lock:
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            rows = existing.get("snapshots", []) if isinstance(existing, dict) else []
            if not isinstance(rows, list):
                rows = []
        except (OSError, ValueError, TypeError):
            rows = []
        videos = []
        for group in (analytics.get("formats") or {}).values():
            for v in group.get("videos") or []:
                videos.append({key: v.get(key) for key in (
                    "id", "titre", "format", "date_publication", "duree_secondes", "vues",
                    "vues_analytics_periode", "heures_regardees", "vues_engagees",
                    "duree_moyenne_vue_sec", "pourcentage_moyen_vu", "abonnements_gagnes",
                    "likes_analytics", "commentaires_analytics", "impressions", "ctr",
                    "metric_meta", "retention_points", "retention_point_meta", "retention_anomalies"
                )})
        snap = {"schema_version": 1, "retrieved_at": datetime.now(timezone.utc).isoformat(),
                "channel_id": channel_id, "period": analytics.get("period"),
                "status": analytics.get("status"), "formats_summary": {
                    key: {"count": value.get("count"), "vues_lifetime": value.get("vues"),
                          "heures_regardees": value.get("heures_regardees")}
                    for key, value in (analytics.get("formats") or {}).items()},
                "channel_progress": analytics.get("channel_progress") or [], "videos": videos}
        rows.append(snap)
        rows = rows[-max(1, int(max_snapshots)):]
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps({"schema_version": 1, "snapshots": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)
    return True
