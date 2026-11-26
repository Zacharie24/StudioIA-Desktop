#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
StudioIA Desktop - Verification automatique des mises a jour (git)

Le signal de mise a jour = nouveaux commits sur origin/<branche>
du depot git C:\\StudioIA-Desktop (remote GitHub).

Design :
  - Echec SILENCIEUX hors ligne : aucune exception n'est propagee,
    l'interface (web dashboard) ne doit jamais etre bloquee ni afficher
    d'erreur au demarrage.
  - Utilisable en CLI (python modules/updater.py --check / --install)
    ET importe par le dashboard web (web/main.py).

Note encodage : config.json est lu en utf-8-sig (BOM present) et ecrit
en utf-8 sans BOM. Les chemins sont resolus via core/paths (RACINE_APP),
jamais codés en dur.
"""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime

# Chemin du depot git : racine de l'application (C:\StudioIA-Desktop
# en mode source, ou le dossier installe).
try:
    from core import paths
    APP_DIR = str(paths.RACINE_APP)
except Exception:
    APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BRANCHE = "master"
TIMEOUT_S = 30  # jamais de blocage reseau infini


# ---------------------------------------------------------------------
# Helpers config (via core/paths pour respecter la fusion config.json /
# config.local.json / config utilisateur)
# ---------------------------------------------------------------------
def lire_config():
    try:
        return paths.lire_config()
    except Exception:
        try:
            with open(os.path.join(APP_DIR, "config.json"), "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception:
            return {}


def ecrire_config(config):
    try:
        paths.ecrire_config(config)
    except Exception:
        try:
            with open(os.path.join(APP_DIR, "config.json"), "w", encoding="utf-8") as f:
                json.dump(config, f, indent=2, ensure_ascii=False)
        except Exception:
            pass


# ---------------------------------------------------------------------
# Helpers git
# ---------------------------------------------------------------------
def _git(*args, timeout=TIMEOUT_S):
    """Exécute git dans APP_DIR. Retourne (code_retour, sortie). Jamais d'exception."""
    try:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.run(
            ["git", "-C", APP_DIR] + list(args),
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=flags,
        )
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except Exception as exc:
        return -1, str(exc)


# ---------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------
def verifier_maj():
    """Vérifie si de nouveaux commits existent sur origin/<branche>.

    Retourne un dict : disponible, nb_commits, local_hash, distant_hash, erreur.
    Toute erreur (hors ligne, git absent, branche distante manquante) retourne
    un dict avec disponible=False et erreur defini - jamais d'exception.
    """
    try:
        # 1. Recuperer les references distantes (hors ligne -> echec propre)
        rc, _out = _git("fetch", "origin")
        if rc != 0:
            return {"disponible": False, "nb_commits": 0,
                    "local_hash": "", "distant_hash": "", "erreur": "offline"}

        # 2. Hash local
        rc_l, local = _git("rev-parse", "HEAD")
        if rc_l != 0:
            local = ""

        # 3. Hash distant (origin/master)
        rc_d, distant = _git("rev-parse", "origin/" + BRANCHE)
        distant = distant.strip() if distant else ""
        if rc_d != 0 or not distant:
            return {"disponible": False, "nb_commits": 0,
                    "local_hash": (local or "").strip(),
                    "distant_hash": "", "erreur": "pas de branche distante"}

        local = (local or "").strip()
        if local == distant:
            return {"disponible": False, "nb_commits": 0,
                    "local_hash": local, "distant_hash": distant, "erreur": None}

        # 4. Nombre de commits locaux absents du distant
        rc_n, n = _git("rev-list", "--count", "HEAD..origin/" + BRANCHE)
        try:
            nb = int(n.strip().splitlines()[0]) if n.strip() else 0
        except Exception:
            nb = 0

        return {"disponible": nb > 0, "nb_commits": nb,
                "local_hash": local, "distant_hash": distant, "erreur": None}
    except Exception as exc:
        return {"disponible": False, "nb_commits": 0,
                "local_hash": "", "distant_hash": "", "erreur": str(exc)}


def installer_maj():
    """Installe les mises a jour. Retourne dict {ok, message}.

    - Sauvegarde les modifications locales (commit auto) si l'arbre est sale.
    - git pull --ff-only origin master : jamais de merge, jamais de force.
    - pip install -r requirements.txt si le fichier existe (optionnel).
    """
    try:
        # 0. Fetch (hors ligne -> arret propre)
        rc, _out = _git("fetch", "origin")
        if rc != 0:
            return {"ok": False, "message": "Impossible de contacter GitHub (hors ligne)."}

        # 1. Sauvegarder les modifications locales si arbre sale
        rc_s, status = _git("status", "--porcelain")
        if rc_s == 0 and status.strip():
            rc_c, out_c = _git(
                "-c", "user.name=StudioIA", "-c", "user.email=studioia@local",
                "commit", "-am", "sauvegarde automatique avant mise a jour",
            )
            bas = out_c.lower()
            if rc_c != 0 and "nothing to commit" not in bas and "nothing added to commit" not in bas:
                return {"ok": False,
                        "message": "Modifications locales non sauvegardables : " + out_c.strip()}

        # 2. Mise a jour ff-only
        rc_p, out_p = _git("pull", "--ff-only", "origin", BRANCHE)
        if rc_p != 0:
            return {"ok": False,
                    "message": "Echec de la mise a jour (divergence locale ?) : " + out_p.strip()}

        # 3. pip optionnel (tolérant)
        req = os.path.join(APP_DIR, "requirements.txt")
        if os.path.exists(req):
            try:
                flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-r", req],
                    capture_output=True, text=True, timeout=600, creationflags=flags,
                )
            except Exception:
                pass

        return {"ok": True, "message": "Mise a jour installee. Redemarrez StudioIA."}
    except Exception as exc:
        return {"ok": False, "message": "Erreur pendant la mise a jour : " + str(exc)}


# ---------------------------------------------------------------------
# Gestion de la config (intervalle, anti-harcèlement)
# ---------------------------------------------------------------------
def mettre_a_jour_derniere_verif():
    config = lire_config()
    config["derniere_verif_maj"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    ecrire_config(config)


def maj_dispo_depuis_intervalle():
    """True si l'intervalle configuré est écoulé depuis la dernière vérification."""
    config = lire_config()
    if not config.get("verif_maj_auto", True):
        return False
    try:
        intervalle = int(config.get("intervalle_verif_maj_min", 120))
    except Exception:
        intervalle = 120
    derniere = config.get("derniere_verif_maj", "")
    if not derniere:
        return True
    try:
        last = datetime.fromisoformat(derniere)
        return (datetime.now() - last).total_seconds() >= intervalle * 60
    except Exception:
        return True


def maj_deja_vue(distant_hash):
    """True si ce hash distant a déjà été proposé (bouton « Plus tard »)."""
    if not distant_hash:
        return False
    config = lire_config()
    return config.get("derniere_version_vue", "") == distant_hash


def marquer_vue(distant_hash):
    config = lire_config()
    if distant_hash:
        config["derniere_version_vue"] = distant_hash
    ecrire_config(config)


# ---------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------
def main_cli():
    parser = argparse.ArgumentParser(
        description="StudioIA Desktop - Verification/installation des mises a jour")
    parser.add_argument("--check", action="store_true",
                        help="Verifie les mises a jour (sortie JSON)")
    parser.add_argument("--install", action="store_true",
                        help="Installe les mises a jour (sortie JSON)")
    args = parser.parse_args()

    if args.install:
        print(json.dumps(installer_maj(), ensure_ascii=False))
    else:
        print(json.dumps(verifier_maj(), ensure_ascii=False))


if __name__ == "__main__":
    main_cli()
