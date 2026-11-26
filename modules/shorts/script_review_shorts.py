# -*- coding: utf-8 -*-
"""
modules/shorts/script_review_shorts.py — Gestion de la revue de script pour Shorts (checkpoint utilisateur)

Fonctions :
- exporter_shorts_pour_revue : Export structuré des scripts Shorts pour l'interface web
- revalider_shorts_apres_edition : Re-validation des scripts modifiés par l'utilisateur
- detecter_modifications_shorts : Diff entre version originale et version éditée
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

# Import du filtre de texte pour révalidation (le même que pour vidéos longues)
sys.path.insert(0, str(paths.MODULES_DIR / "brain"))
from filter_text import filtrer_chapitre, charger_regles

def log(msg: str):
    print(f"[SHORTS_SCRIPT_REVIEW] {msg}")


def lire_json(path: Path) -> dict:
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def ecrire_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def exporter_shorts_pour_revue(projet_path: str) -> dict:
    """
    Exporte les scripts Shorts d'un projet pour la revue utilisateur.

    Args:
        projet_path: Chemin vers le dossier du projet Shorts

    Returns:
        dict avec structure :
        {
            "project_id": "shorts_xxx",
            "shorts": [
                {"numero": 1, "titre": "Titre 1", "texte": "...", "duree_estimee": 45, "fichier": "scripts/short_01.txt"}
            ],
            "meta": {"total_mots": 1500, "duree_totale_estimee": 165, "nb_shorts": 5}
        }
    """
    p = Path(projet_path)
    if not p.exists():
        raise ValueError(f"Projet introuvable: {projet_path}")

    plan_json = p / "plan.json"
    if not plan_json.exists():
        raise ValueError(f"plan.json introuvable dans {projet_path}")

    plan_data = lire_json(plan_json)
    project_id = plan_data.get("id", p.name)

    scripts_dir = p / "scripts"
    if not scripts_dir.exists():
        raise ValueError(f"Dossier scripts/ introuvable dans {projet_path}")

    # Lire les fichiers de scripts
    shorts = []
    texte_complet_parts = []
    total_mots = 0

    for script_file in sorted(scripts_dir.glob("*.txt")):
        # Extraire le numéro du short
        nom = script_file.stem  # ex: short_01, short_001
        try:
            num = int(''.join(filter(str.isdigit, nom)))
        except ValueError:
            num = len(shorts) + 1

        texte = script_file.read_text(encoding="utf-8")
        nb_mots = len(texte.split())
        total_mots += nb_mots

        # Durée estimée : ~130 mots/minute
        duree_estimee = round(nb_mots / 130 * 60)

        # Titre : essayer de le lire depuis plan.json
        titre = f"Short {num}"
        titres_plan = plan_data.get("titres", [])
        if num - 1 < len(titres_plan):
            titre = titres_plan[num - 1]

        shorts.append({
            "numero": num,
            "titre": titre,
            "texte": texte,
            "duree_estimee": duree_estimee,
            "nb_mots": nb_mots,
            "fichier": str(script_file.relative_to(p))
        })

        texte_complet_parts.append(f"=== {titre} ===\n{texte}")

    texte_complet = "\n\n".join(texte_complet_parts)
    duree_totale = round(total_mots / 130)

    # Sauvegarder l'export pour la revue
    review_dir = p / "review"
    review_dir.mkdir(exist_ok=True)

    export_data = {
        "project_id": project_id,
        "shorts": shorts,
        "texte_complet": texte_complet,
        "meta": {
            "total_mots": total_mots,
            "duree_totale_estimee": duree_totale,
            "nb_shorts": len(shorts)
        }
    }

    ecrire_json(review_dir / "shorts_review.json", export_data)
    # Aussi sauvegarder en texte simple pour affichage rapide
    (review_dir / "shorts_complets.txt").write_text(texte_complet, encoding="utf-8")

    log(f"Export revue Shorts: {len(shorts)} shorts, {total_mots} mots, ~{duree_totale}min")
    return export_data


def revalider_shorts(projet_path: str, shorts_modifies: List[Dict[str, Any]]) -> dict:
    """
    Re-valide les scripts Shorts modifiés par l'utilisateur via filter_text.

    Args:
        projet_path: Chemin vers le dossier du projet
        shorts_modifies: Liste de dicts {"numero": int, "texte": str, "titre": str}

    Returns:
        dict: {"ok": True, "corrections": int, "shorts": [...], "erreurs": [...]}
    """
    p = Path(projet_path)
    if not p.exists():
        return {"ok": False, "erreur": f"Projet introuvable: {projet_path}"}

    # Charger les règles du profil
    regles = charger_regles()

    total_corrections = 0
    shorts_valides = []
    erreurs = []

    for sh_mod in shorts_modifies:
        num = sh_mod.get("numero")
        texte = sh_mod.get("texte", "")
        titre = sh_mod.get("titre", f"Short {num}")

        if not texte.strip():
            erreurs.append(f"Short {num}: texte vide")
            continue

        script_file = p / "scripts" / f"short_{num:02d}.txt"

        try:
            # Écrire le texte modifié temporairement
            script_file.write_text(texte, encoding="utf-8")

            # Filtrer le script (is_long_video=False pour Shorts)
            corrections = filtrer_chapitre(str(script_file), regles, is_long_video=False)
            total_corrections += corrections

            # Relire le texte filtré
            texte_filtre = script_file.read_text(encoding="utf-8")
            nb_mots = len(texte_filtre.split())

            shorts_valides.append({
                "numero": num,
                "titre": titre,
                "texte": texte_filtre,
                "nb_mots": nb_mots,
                "corrections": corrections
            })

            log(f"Short {num} revalidé: {corrections} corrections, {nb_mots} mots")

        except Exception as e:
            erreurs.append(f"Short {num}: {str(e)}")
            log(f"Erreur revalidation Short {num}: {e}")

    # Mettre à jour l'export de revue
    try:
        exporter_shorts_pour_revue(projet_path)
    except Exception as e:
        log(f"Erreur mise à jour export revue: {e}")

    return {
        "ok": len(erreurs) == 0,
        "corrections_totales": total_corrections,
        "shorts": shorts_valides,
        "erreurs": erreurs
    }


def detecter_modifications_shorts(shorts_originaux: List[Dict[str, Any]], shorts_modifies: List[Dict[str, Any]]) -> dict:
    """
    Compare les Shorts originaux et modifiés pour détecter les changements.

    Args:
        shorts_originaux: Liste depuis shorts_review.json (avec texte original)
        shorts_modifies: Liste envoyée par l'utilisateur (texte potentiellement modifié)

    Returns:
        dict: {
            "modifications": [
                {"numero": 1, "type": "texte_modifie", "diff": "..."},
                {"numero": 2, "type": "titre_modifie", "ancien": "...", "nouveau": "..."}
            ],
            "nb_shorts_modifies": 2,
            "resume": "2 shorts modifiés sur 5"
        }
    """
    # Indexer les originaux par numéro
    originaux_by_num = {sh.get("numero"): sh for sh in shorts_originaux}

    modifications = []

    for sh_mod in shorts_modifies:
        num = sh_mod.get("numero")
        sh_orig = originaux_by_num.get(num)

        if not sh_orig:
            modifications.append({
                "numero": num,
                "type": "nouveau_short",
                "titre": sh_mod.get("titre", "")
            })
            continue

        # Comparer le texte
        texte_orig = sh_orig.get("texte", "").strip()
        texte_mod = sh_mod.get("texte", "").strip()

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
                "titre_ancien": sh_orig.get("titre", ""),
                "titre_nouveau": sh_mod.get("titre", sh_orig.get("titre", "")),
                "mots_avant": len(mots_orig),
                "mots_apres": len(mots_mod),
                "diff_pct": round((len(mots_mod) - len(mots_orig)) / max(1, len(mots_orig)) * 100)
            })

        # Comparer le titre
        elif sh_orig.get("titre") != sh_mod.get("titre"):
            modifications.append({
                "numero": num,
                "type": "titre_modifie",
                "titre_ancien": sh_orig.get("titre", ""),
                "titre_nouveau": sh_mod.get("titre", "")
            })

    return {
        "modifications": modifications,
        "nb_shorts_modifies": len(modifications),
        "resume": f"{len(modifications)} short(s) modifié(s) sur {len(shorts_originaux)}"
    }


def get_shorts_review_data(projet_path: str) -> Optional[dict]:
    """
    Récupère les données de revue existantes (si déjà exporté).
    """
    p = Path(projet_path)
    review_file = p / "review" / "shorts_review.json"
    if review_file.exists():
        return lire_json(review_file)
    return None


if __name__ == "__main__":
    # Test rapide
    if len(sys.argv) > 1:
        projet_path = sys.argv[1]
        print("=== Test exporter_shorts_pour_revue ===")
        data = exporter_shorts_pour_revue(projet_path)
        print(f"Projet: {data['project_id']}")
        print(f"Shorts: {data['meta']['nb_shorts']}")
        print(f"Mots totaux: {data['meta']['total_mots']}")
        print(f"Durée estimée: {data['meta']['duree_totale_estimee']} min")
        for sh in data["shorts"]:
            print(f"  Short {sh['numero']:02d}: {sh['titre']} ({sh['nb_mots']} mots, ~{sh['duree_estimee']}s)")