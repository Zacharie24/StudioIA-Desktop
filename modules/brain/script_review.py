# -*- coding: utf-8 -*-
"""
modules/brain/script_review.py — Gestion de la revue de script (checkpoint utilisateur)

Fonctions :
- exporter_chapitres_pour_revue : Export structuré des chapitres pour l'interface web
- revalider_script_apres_edition : Re-validation des chapitres modifiés par l'utilisateur
- detecter_modifications : Diff entre version originale et version éditée
"""

import json
import os
import sys
from pathlib import Path
from typing import List, Dict, Any, Optional

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(_rac))
    from core import paths

# Import du filtre de texte pour révalidation
sys.path.insert(0, str(paths.MODULES_DIR / "brain"))
from filter_text import filtrer_chapitre, charger_regles

def log(msg: str):
    print(f"[SCRIPT_REVIEW] {msg}")


def lire_json(path: Path) -> dict:
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def ecrire_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def exporter_chapitres_pour_revue(projet_path: str) -> dict:
    """
    Exporte les chapitres d'un projet pour la revue utilisateur.

    Args:
        projet_path: Chemin vers le dossier du projet

    Returns:
        dict avec structure :
        {
            "project_id": "mon_projet",
            "chapitres": [
                {"numero": 1, "titre": "Ouverture", "texte": "...", "duree_estimee": 45, "fichier": "chapters/ch01.txt"}
            ],
            "texte_complet": "Chapitre 1...\n\nChapitre 2...",
            "meta": {"total_mots": 1500, "duree_totale_estimee": 165}
        }
    """
    p = Path(projet_path)
    if not p.exists():
        raise ValueError(f"Projet introuvable: {projet_path}")

    project_json = p / "project.json"
    if not project_json.exists():
        raise ValueError(f"project.json introuvable dans {projet_path}")

    project_data = lire_json(project_json)
    project_id = project_data.get("id", p.name)

    chapters_dir = p / "chapters"
    if not chapters_dir.exists():
        raise ValueError(f"Dossier chapters/ introuvable dans {projet_path}")

    # Lire les fichiers de chapitres
    chapitres = []
    texte_complet_parts = []
    total_mots = 0

    for ch_file in sorted(chapters_dir.glob("*.txt")):
        # Extraire le numéro du chapitre
        nom = ch_file.stem  # ex: ch01, ch001
        try:
            num = int(''.join(filter(str.isdigit, nom)))
        except ValueError:
            num = len(chapitres) + 1

        texte = ch_file.read_text(encoding="utf-8")
        nb_mots = len(texte.split())
        total_mots += nb_mots

        # Durée estimée : ~130 mots/minute
        duree_estimee = round(nb_mots / 130 * 60)

        # Titre : essayer de le lire depuis project.json chapitres_data
        titre = f"Chapitre {num}"
        chapitres_data = project_data.get("chapitres", [])
        for ch_data in chapitres_data:
            if ch_data.get("id") == f"ch{num:02d}" or ch_data.get("script_file", "").endswith(f"ch{num:02d}.txt"):
                titre = ch_data.get("titre", titre)
                break

        chapitres.append({
            "numero": num,
            "titre": titre,
            "texte": texte,
            "duree_estimee": duree_estimee,
            "nb_mots": nb_mots,
            "fichier": str(ch_file.relative_to(p))
        })

        texte_complet_parts.append(f"=== {titre} ===\n{texte}")

    texte_complet = "\n\n".join(texte_complet_parts)
    duree_totale = round(total_mots / 130)

    # Sauvegarder l'export pour la revue
    review_dir = p / "review"
    review_dir.mkdir(exist_ok=True)

    export_data = {
        "project_id": project_id,
        "chapitres": chapitres,
        "texte_complet": texte_complet,
        "meta": {
            "total_mots": total_mots,
            "duree_totale_estimee": duree_totale,
            "nb_chapitres": len(chapitres)
        }
    }

    ecrire_json(review_dir / "script_review.json", export_data)
    # Aussi sauvegarder en texte simple pour affichage rapide
    (review_dir / "script_complet.txt").write_text(texte_complet, encoding="utf-8")

    log(f"Export revue script: {len(chapitres)} chapitres, {total_mots} mots, ~{duree_totale}min")
    return export_data


def revalider_chapitres(projet_path: str, chapitres_modifies: List[Dict[str, Any]]) -> dict:
    """
    Re-valide les chapitres modifiés par l'utilisateur via filter_text.

    Args:
        projet_path: Chemin vers le dossier du projet
        chapitres_modifies: Liste de dicts {"numero": int, "texte": str, "titre": str}

    Returns:
        dict: {"ok": True, "corrections": int, "chapitres": [...], "erreurs": [...]}
    """
    p = Path(projet_path)
    if not p.exists():
        return {"ok": False, "erreur": f"Projet introuvable: {projet_path}"}

    # Charger les règles du profil
    regles = charger_regles()

    # Détecter si vidéo longue
    is_long_video = False
    project_json = p / "project.json"
    if project_json.exists():
        project_data = lire_json(project_json)
        if project_data.get("type_contenu") == "priere" or project_data.get("meta", {}).get("duree_cible", 0) > 5:
            is_long_video = True

    total_corrections = 0
    chapitres_valides = []
    erreurs = []

    for ch_mod in chapitres_modifies:
        num = ch_mod.get("numero")
        texte = ch_mod.get("texte", "")
        titre = ch_mod.get("titre", f"Chapitre {num}")

        if not texte.strip():
            erreurs.append(f"Chapitre {num}: texte vide")
            continue

        ch_file = p / "chapters" / f"ch{num:02d}.txt"

        try:
            # Écrire le texte modifié temporairement
            ch_file.write_text(texte, encoding="utf-8")

            # Filtrer le chapitre
            corrections = filtrer_chapitre(str(ch_file), regles, is_long_video=is_long_video)
            total_corrections += corrections

            # Relire le texte filtré
            texte_filtre = ch_file.read_text(encoding="utf-8")
            nb_mots = len(texte_filtre.split())

            chapitres_valides.append({
                "numero": num,
                "titre": titre,
                "texte": texte_filtre,
                "nb_mots": nb_mots,
                "corrections": corrections
            })

            log(f"Chapitre {num} revalidé: {corrections} corrections, {nb_mots} mots")

        except Exception as e:
            erreurs.append(f"Chapitre {num}: {str(e)}")
            log(f"Erreur revalidation chapitre {num}: {e}")

    # Mettre à jour l'export de revue
    try:
        exporter_chapitres_pour_revue(projet_path)
    except Exception as e:
        log(f"Erreur mise à jour export revue: {e}")

    return {
        "ok": len(erreurs) == 0,
        "corrections_totales": total_corrections,
        "chapitres": chapitres_valides,
        "erreurs": erreurs
    }


def detecter_modifications(chapitres_originaux: List[Dict[str, Any]], chapitres_modifies: List[Dict[str, Any]]) -> dict:
    """
    Compare les chapitres originaux et modifiés pour détecter les changements.

    Args:
        chapitres_originaux: Liste depuis script_review.json (avec texte original)
        chapitres_modifies: Liste envoyée par l'utilisateur (texte potentiellement modifié)

    Returns:
        dict: {
            "modifications": [
                {"numero": 1, "type": "texte_modifie", "diff": "..."},
                {"numero": 2, "type": "titre_modifie", "ancien": "...", "nouveau": "..."}
            ],
            "nb_chapitres_modifies": 2,
            "resume": "2 chapitres modifiés sur 5"
        }
    """
    # Indexer les originaux par numéro
    originaux_by_num = {ch.get("numero"): ch for ch in chapitres_originaux}

    modifications = []

    for ch_mod in chapitres_modifies:
        num = ch_mod.get("numero")
        ch_orig = originaux_by_num.get(num)

        if not ch_orig:
            modifications.append({
                "numero": num,
                "type": "nouveau_chapitre",
                "titre": ch_mod.get("titre", "")
            })
            continue

        # Comparer le texte
        texte_orig = ch_orig.get("texte", "").strip()
        texte_mod = ch_mod.get("texte", "").strip()

        if texte_orig != texte_mod:
            # Calculer un diff simple
            mots_orig = texte_orig.split()
            mots_mod = texte_mod.split()

            if len(mots_mod) > len(mots_orig) * 1.5:
                type_modif = "texte_etendu"
            elif len(mots_mod) < len(mots_orig) * 0.5:
                type_modif = "texte_reduit"
            else:
                type_modif = "texte_modifie"

            modifications.append({
                "numero": num,
                "type": type_modif,
                "titre_ancien": ch_orig.get("titre", ""),
                "titre_nouveau": ch_mod.get("titre", ch_orig.get("titre", "")),
                "mots_avant": len(mots_orig),
                "mots_apres": len(mots_mod),
                "diff_pct": round((len(mots_mod) - len(mots_orig)) / max(1, len(mots_orig)) * 100)
            })

        # Comparer le titre
        elif ch_orig.get("titre") != ch_mod.get("titre"):
            modifications.append({
                "numero": num,
                "type": "titre_modifie",
                "titre_ancien": ch_orig.get("titre", ""),
                "titre_nouveau": ch_mod.get("titre", "")
            })

    return {
        "modifications": modifications,
        "nb_chapitres_modifies": len(modifications),
        "resume": f"{len(modifications)} chapitre(s) modifié(s) sur {len(chapitres_originaux)}"
    }


def get_script_review_data(projet_path: str) -> Optional[dict]:
    """
    Récupère les données de revue existantes (si déjà exporté).
    """
    p = Path(projet_path)
    review_file = p / "review" / "script_review.json"
    if review_file.exists():
        return lire_json(review_file)
    return None


if __name__ == "__main__":
    # Test rapide
    if len(sys.argv) > 1:
        projet_path = sys.argv[1]
        print("=== Test exporter_chapitres_pour_revue ===")
        data = exporter_chapitres_pour_revue(projet_path)
        print(f"Projet: {data['project_id']}")
        print(f"Chapitres: {data['meta']['nb_chapitres']}")
        print(f"Mots totaux: {data['meta']['total_mots']}")
        print(f"Durée estimée: {data['meta']['duree_totale_estimee']} min")
        for ch in data["chapitres"]:
            print(f"  Ch{ch['numero']:02d}: {ch['titre']} ({ch['nb_mots']} mots, ~{ch['duree_estimee']}s)")