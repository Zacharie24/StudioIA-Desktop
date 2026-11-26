# -*- coding: utf-8 -*-
"""Accès mobile privé via Tailscale.

StudioIA reste lié à 127.0.0.1. Tailscale établit un tunnel HTTPS privé entre
les appareils du même compte, sans port ouvert sur Internet ni IP publique.
L'activation est toujours explicite via l'API : aucun accès distant n'est
publié automatiquement.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path


def executable() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    for candidate in (
        Path(os.environ.get("ProgramFiles", r"C:\\Program Files")) / "Tailscale" / "tailscale.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Tailscale" / "tailscale.exe",
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def _run(*args: str) -> tuple[bool, dict | str]:
    exe = executable()
    if not exe:
        return False, "Tailscale n'est pas installé."
    try:
        result = subprocess.run([exe, *args], capture_output=True, text=True, timeout=15,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    if result.returncode != 0:
        return False, (result.stderr or result.stdout or "Commande Tailscale échouée").strip()
    try:
        return True, json.loads(result.stdout)
    except json.JSONDecodeError:
        return True, result.stdout.strip()


def status() -> dict:
    exe = executable()
    if not exe:
        return {"installed": False, "connected": False, "message": "Installe Tailscale sur le PC et le téléphone."}
    ok, data = _run("status", "--json")
    if not ok:
        return {"installed": True, "connected": False, "message": str(data)}
    backend_state = data.get("BackendState", "") if isinstance(data, dict) else ""
    self_info = data.get("Self", {}) if isinstance(data, dict) else {}
    name = self_info.get("DNSName", "")
    node_id = self_info.get("ID", "")
    enabled = False
    if backend_state == "Running":
        serve_ok, serve_data = _run("serve", "status", "--json")
        if serve_ok and isinstance(serve_data, dict):
            # La forme exacte varie suivant la version de Tailscale. Une
            # configuration Web non vide signifie qu'un Serve est présent.
            enabled = bool(serve_data.get("Web") or serve_data.get("TCP"))
    return {
        "installed": True,
        "connected": backend_state == "Running",
        "enabled": enabled,
        "device_name": name.rstrip("."),
        "serve_activation_url": (
            f"https://login.tailscale.com/f/serve?node={node_id}" if node_id else ""
        ),
        "message": "Prêt" if backend_state == "Running" else "Connecte Tailscale avec le même compte que ton téléphone.",
    }


def enable() -> dict:
    """Publie le dashboard seulement sur le réseau privé Tailscale."""
    current = status()
    if not current["installed"] or not current["connected"]:
        return current
    # Tailscale Serve reste privé au tailnet ; il ne s'agit pas de Funnel
    # public. Le backend FastAPI continue à écouter uniquement localhost.
    # --yes évite une question interactive que l'interface web ne peut pas
    # afficher. Certaines tailnets demandent une approbation unique de Serve :
    # le lien retourné est alors présenté explicitement dans la configuration.
    ok, result = _run("serve", "--bg", "--yes", "8080")
    if not ok:
        hint = current.get("serve_activation_url", "")
        message = str(result)
        if hint:
            message = "Autorise une fois Tailscale Serve, puis réessaie."
        return {**current, "enabled": False, "message": message, "approval_url": hint}
    return {**status(), "enabled": True, "message": "Accès mobile privé activé via Tailscale."}


def disable() -> dict:
    current = status()
    if not current["installed"]:
        return current
    ok, result = _run("serve", "off")
    return {**status(), "enabled": False, "message": "Accès mobile désactivé." if ok else str(result)}
