# -*- coding: utf-8 -*-
"""Régulation légère des ressources pour les générations automatiques.

Le but est de préserver un ordinateur CPU/IGPU : une tâche lourde attend que
la machine redevienne disponible au lieu d'échouer, de saturer la RAM ou de
faire croire à l'utilisateur que l'application est bloquée.
"""
from __future__ import annotations

import time
from typing import Callable

try:
    import psutil
except ImportError:  # Le runtime peut toujours lancer StudioIA sans psutil.
    psutil = None


DEFAULT_MAX_RAM_PERCENT = 82.0
DEFAULT_MAX_CPU_PERCENT = 90.0


def snapshot() -> dict:
    """Retourne les métriques courantes, sans lever d'exception."""
    if psutil is None:
        return {"available": False, "reason": "psutil indisponible"}
    memory = psutil.virtual_memory()
    return {
        "available": True,
        "cpu_percent": round(float(psutil.cpu_percent(interval=0.1)), 1),
        "ram_percent": round(float(memory.percent), 1),
        "ram_available_gib": round(float(memory.available) / 1024 ** 3, 2),
    }


def ready_to_start(max_ram_percent: float = DEFAULT_MAX_RAM_PERCENT,
                   max_cpu_percent: float = DEFAULT_MAX_CPU_PERCENT) -> dict:
    """Détermine si une nouvelle charge CPU/FFmpeg/TTS peut commencer."""
    data = snapshot()
    if not data.get("available"):
        # L'absence du moniteur ne doit pas empêcher l'automatisation.
        return {"ok": True, "reasons": [], "metrics": data}
    reasons = []
    if data["ram_percent"] >= max_ram_percent:
        reasons.append(f"RAM occupée à {data['ram_percent']}%")
    if data["cpu_percent"] >= max_cpu_percent:
        reasons.append(f"CPU occupé à {data['cpu_percent']}%")
    return {"ok": not reasons, "reasons": reasons, "metrics": data}


def wait_for_resources(max_wait_seconds: int = 1800, poll_seconds: int = 10,
                       on_wait: Callable[[dict], None] | None = None) -> dict:
    """Attend automatiquement une fenêtre de ressources, avec limite sûre."""
    started = time.monotonic()
    latest = ready_to_start()
    while not latest["ok"] and time.monotonic() - started < max_wait_seconds:
        if on_wait:
            on_wait(latest)
        time.sleep(max(1, poll_seconds))
        latest = ready_to_start()
    latest["waited_seconds"] = int(time.monotonic() - started)
    return latest
