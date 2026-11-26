"""Lanceur surveillé du serveur web Studio IA.

Le pipeline tourne dans ses propres threads. Ce petit parent surveille seulement
la capacité du serveur FastAPI à répondre sur localhost : si le processus reste
vivant mais que l'interface entière devient muette, il le relance. Les projets,
exports et files d'upload sont persistés sur disque et ne sont jamais supprimés
ou modifiés par ce programme.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HEALTH_URL = "http://127.0.0.1:8080/api/health"
CHECK_EVERY_SECONDS = 2
MAX_CONSECUTIVE_FAILURES = 3
# L'import de FastAPI/Pydantic peut explorer les paquets installés et durer
# plus de 20 secondes sur un disque occupé. Sans cette grâce, le veilleur
# tuait le serveur avant sa première écoute et créait une boucle infinie.
STARTUP_GRACE_SECONDS = 90


def healthy() -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=2.5) as response:
            return response.status == 200
    except OSError:
        return False


def stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def run() -> int:
    process: subprocess.Popen | None = None
    failures = 0
    stopping = False
    browser_opened = False

    def request_stop(*_args) -> None:
        nonlocal stopping
        stopping = True
        if process is not None:
            stop(process)

    signal.signal(signal.SIGINT, request_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, request_stop)

    while not stopping:
        print("[Studio IA] Démarrage du serveur web…", flush=True)
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "web.main:app", "--host", "127.0.0.1", "--port", "8080"],
            cwd=str(ROOT), env=os.environ.copy(),
        )
        failures = 0
        startup_started = time.monotonic()
        last_startup_log = startup_started
        ever_healthy = False
        # Vérifier tout de suite : les 90 s sont une grâce avant redémarrage,
        # pas un délai à attendre avant d'ouvrir l'interface.
        while not stopping and process.poll() is None:
            if healthy():
                failures = 0
                ever_healthy = True
                if not browser_opened:
                    try:
                        webbrowser.open("http://127.0.0.1:8080", new=2)
                        print("[Studio IA] Interface ouverte dans le navigateur.", flush=True)
                    except Exception as exc:
                        print(f"[Studio IA] Ouverture automatique impossible : {exc}", flush=True)
                    browser_opened = True
            else:
                elapsed = time.monotonic() - startup_started
                if not ever_healthy and elapsed < STARTUP_GRACE_SECONDS:
                    if elapsed >= 10 and time.monotonic() - last_startup_log >= 10:
                        print(f"[Studio IA] Serveur en démarrage ({int(elapsed)} s)…", flush=True)
                        last_startup_log = time.monotonic()
                else:
                    failures += 1
                    print(f"[Studio IA] Santé serveur indisponible ({failures}/{MAX_CONSECUTIVE_FAILURES})", flush=True)
                    if failures >= MAX_CONSECUTIVE_FAILURES:
                        print("[Studio IA] Serveur figé détecté : redémarrage sécurisé.", flush=True)
                        stop(process)
                        break
            time.sleep(CHECK_EVERY_SECONDS)
        if not stopping:
            # Évite une boucle serrée si l'environnement empêche temporairement
            # l'ouverture du port (antivirus, mise à jour, port déjà occupé).
            time.sleep(2)
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
