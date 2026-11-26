"""Etat de sante mis en cache des services externes.

Les pages web ne doivent jamais dependre d'un appel reseau. Les verifications
Pexels et YouTube sont executees en arriere-plan et leur dernier resultat est
conserve localement, avec une date et une duree de validite.
"""

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core import paths

_LOCK = threading.Lock()
_REFRESH_LOCK = threading.Lock()
CACHE_PATH = paths.DATA_DIR / "data" / "cache" / "service_health.json"
TTL_SECONDS = 300


def _now():
    return datetime.now(timezone.utc)


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _default() -> dict:
    return {
        "updated_at": None,
        "expires_at": None,
        "services": {
            "pexels": {"ok": None, "status": "unknown", "erreur": "Pas encore vérifié"},
            "youtube": {"ok": None, "status": "unknown", "erreur": "Pas encore vérifié"},
        },
    }


def read_health() -> dict:
    with _LOCK:
        try:
            data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
            if isinstance(data.get("services"), dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return _default()


def is_stale(data: dict | None = None) -> bool:
    data = data or read_health()
    try:
        return _now() >= datetime.fromisoformat(data["expires_at"])
    except (KeyError, TypeError, ValueError):
        return True


def _test_services() -> dict:
    """Tests bornes, executes hors du thread de rendu web."""
    from modules import diagnostic
    config = paths.lire_config()

    # Les fonctions existantes ont des timeouts courts. Toute exception reste
    # un etat de service et ne peut jamais empecher l'interface de repondre.
    def bounded(name, test, timeout_seconds=4):
        result, failure = {}, {}

        def run():
            try:
                result["value"] = test() or {}
            except Exception as exc:
                failure["error"] = str(exc)

        worker = threading.Thread(target=run, name=f"service-check-{name}", daemon=True)
        worker.start()
        worker.join(timeout_seconds)
        if worker.is_alive():
            return {"ok": False, "status": "timeout",
                    "erreur": f"Vérification interrompue après {timeout_seconds}s"}
        if failure:
            return {"ok": False, "status": "error", "erreur": failure["error"]}
        value = result.get("value", {})
        return {"ok": bool(value.get("ok")),
                "status": "ok" if value.get("ok") else "error",
                "erreur": value.get("erreur")}

    results = {}
    for name, test in (
        ("pexels", lambda: diagnostic._tester_pexels(config.get("pexels_api_key", ""))),
        ("youtube", diagnostic._tester_youtube),
    ):
        results[name] = bounded(name, test)
    return results


def refresh_health() -> dict:
    """Rafraichit le cache. A appeler seulement depuis une tache de fond."""
    with _REFRESH_LOCK:
        results = _test_services()
        now = _now()
        data = {
            "updated_at": now.isoformat(),
            "expires_at": (now + timedelta(seconds=TTL_SECONDS)).isoformat(),
            "services": results,
        }
        with _LOCK:
            _atomic_write(CACHE_PATH, data)
        return data


def refresh_in_background(force: bool = False) -> bool:
    """Demande un refresh unique sans attendre le reseau."""
    current = read_health()
    if not force and not is_stale(current):
        return False
    if _REFRESH_LOCK.locked():
        return False
    threading.Thread(target=refresh_health, name="studioia-service-health", daemon=True).start()
    return True


def cached_for_ui() -> dict:
    """Retourne instantanement l'etat connu et declenche un refresh si besoin."""
    data = read_health()
    stale = is_stale(data)
    if stale:
        refresh_in_background()
    services = data.get("services", {})
    return {
        "pexels": services.get("pexels", _default()["services"]["pexels"]),
        "youtube": services.get("youtube", _default()["services"]["youtube"]),
        "stale": stale,
        "updated_at": data.get("updated_at"),
    }
