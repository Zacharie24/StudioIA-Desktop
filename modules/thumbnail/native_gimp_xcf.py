# -*- coding: utf-8 -*-
"""Génération contrôlée de XCF natifs avec GIMP 3."""
import os
import subprocess
import sys
import time
from pathlib import Path


def log(message):
    print(f"[NATIVE_GIMP_XCF] {message}")


def _console_gimp():
    candidates = [
        Path(r"C:\Program Files\GIMP 3\bin\gimp-console-3.2.exe"),
        Path(r"C:\Program Files\GIMP 3\bin\gimp-console-3.0.exe"),
        Path(r"C:\Program Files\GIMP 3\bin\gimp-console.exe"),
    ]
    return next((p for p in candidates if p.exists()), None)


def creer_xcf_natif(background_path: Path, meta_path: Path, output_path: Path,
                    timeout: int = 45):
    """Crée un XCF à textes natifs; retourne ``None`` en cas d'échec clair."""
    console = _console_gimp()
    batch_script = Path(__file__).with_name("native_gimp_batch.py")
    runner_script = Path(__file__).with_name("native_gimp_runner.py")
    if not console or not batch_script.exists() or not runner_script.exists():
        log("GIMP 3 natif indisponible")
        return None

    output_path = Path(output_path)
    done_path = output_path.with_suffix(".xcf.done")
    error_path = output_path.with_suffix(".xcf.error.log")
    for p in (output_path, done_path, error_path):
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass

    wrapper = f"exec(open(r'{str(runner_script)}',encoding='utf-8').read())"
    env = os.environ.copy()
    env["PATH"] = str(console.parent) + os.pathsep + env.get("PATH", "")
    env["STUDIOIA_XCF_BACKGROUND"] = str(background_path)
    env["STUDIOIA_XCF_META"] = str(meta_path)
    env["STUDIOIA_XCF_OUTPUT"] = str(output_path)
    env["STUDIOIA_XCF_DONE"] = str(done_path)
    env["STUDIOIA_XCF_BATCH"] = str(batch_script)
    env["STUDIOIA_XCF_ERROR"] = str(error_path)

    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    proc = subprocess.Popen(
        [str(console), "--no-interface", "--batch-interpreter=python-fu-eval", "-b", wrapper],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
        creationflags=creationflags,
    )
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            if done_path.exists() and output_path.exists() and output_path.stat().st_size > 50000:
                layers = done_path.read_text(encoding="utf-8", errors="replace").strip()
                log(f"XCF natif créé ({layers} calques): {output_path}")
                return output_path
            if proc.poll() is not None:
                break
            time.sleep(0.25)
        detail = ""
        if error_path.exists():
            detail = error_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1]
        log(f"Échec/timeout après {timeout}s: {output_path} {detail}")
        return None
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        try:
            done_path.unlink(missing_ok=True)
        except OSError:
            pass
