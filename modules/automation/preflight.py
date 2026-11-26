# -*- coding: utf-8 -*-
"""Pré-vol déterministe avant la production.

Ce contrôle ne contacte jamais une API cloud et ne révèle aucune clé. Il
signale les dépendances optionnelles, mais ne bloque une génération que pour
les prérequis sans lesquels un export fiable est impossible : espace disque,
FFmpeg et FFprobe.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from core import paths
from modules.automation.resource_manager import ready_to_start


MIN_FREE_GIB = 5


def _command(name: str, candidates: tuple[str, ...] = ()) -> dict[str, Any]:
    executable = shutil.which(name)
    if not executable:
        executable = next((path for path in candidates if Path(path).is_file()), None)
    return {
        "ok": bool(executable),
        "executable": executable or "",
        "message": "OK" if executable else f"{name} introuvable dans PATH",
    }


def _disk(destination: Path) -> dict[str, Any]:
    destination.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(destination)
    free_gib = round(usage.free / 1024**3, 2)
    return {
        "ok": free_gib >= MIN_FREE_GIB,
        "free_gib": free_gib,
        "required_gib": MIN_FREE_GIB,
        "message": "OK" if free_gib >= MIN_FREE_GIB else (
            f"Espace disque insuffisant : {free_gib} Gio libres, "
            f"minimum {MIN_FREE_GIB} Gio"
        ),
    }


def run_preflight(config: dict | None = None, export_dir: str | Path | None = None) -> dict[str, Any]:
    """Retourne un rapport sérialisable avant de lancer un pipeline.

    ``blocking`` est volontairement limité aux dépendances fondamentales. Les
    fournisseurs optionnels (PhotoCraft, Ollama, Pexels, APIs) sont listés dans les
    avertissements afin qu'un projet local puisse encore être repris.
    """
    config = config or paths.lire_config()
    destination = Path(export_dir) if export_dir else paths.PROJECTS_DIR
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    checks: dict[str, dict[str, Any]] = {
        "disk": _disk(destination),
        "ffmpeg": _command("ffmpeg"),
        "ffprobe": _command("ffprobe"),
        "ollama_binary": _command("ollama"),
        "photocraft": _command("photocraft", candidates=(
            r"C:\\Program Files\\PhotoCraft\\PhotoCraft.exe",
            r"C:\\Program Files\\ArtCraft\\PhotoCraft.exe",
            str(Path(local_app_data) / "Programs" / "PhotoCraft" / "PhotoCraft.exe") if local_app_data else "",
        )),
        "shotcut": _command("shotcut", candidates=(
            str(Path(local_app_data) / "Programs" / "Shotcut" / "shotcut.exe") if local_app_data else "",
            r"C:\\Program Files\\Shotcut\\shotcut.exe",
        )),
    }
    # Les secrets ne sont jamais inclus : uniquement l'état de configuration.
    checks["pexels_config"] = {
        "ok": bool(config.get("pexels_api_key")),
        "message": "Configuré" if config.get("pexels_api_key") else "Clé Pexels absente (médias distants indisponibles)",
    }
    resources = ready_to_start()
    checks["resources"] = {
        "ok": resources["ok"],
        "message": "OK" if resources["ok"] else "; ".join(resources["reasons"]),
        "metrics": resources.get("metrics", {}),
    }
    blocking = [name for name in ("disk", "ffmpeg", "ffprobe") if not checks[name]["ok"]]
    warnings = [name for name, result in checks.items() if not result["ok"] and name not in blocking]
    return {
        "ok": not blocking,
        "blocking": blocking,
        "warnings": warnings,
        "checks": checks,
        "destination": str(destination),
    }
