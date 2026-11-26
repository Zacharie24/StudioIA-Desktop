# -*- coding: utf-8 -*-
"""
planner.py — PrayerPlanner : plan structuré d'une prière longue.

Un « plan » de prière n'est PAS une simple liste de titres : c'est un document
qui décide la FORME de la prière avant qu'un mot ne soit écrit :
    - une architecture parmi les 15 (adoration, intercession, combat...)
    - des sections ordonnées (aspects spirituels uniques, pas des redites)
    - de la recherche réelle (Wikipedia / web) injectée par section
    - une mémoire anti-redite (ce qui a déjà été prié est exclu)
    - un rejet par similarité : un plan trop proche d'un plan passé est RÉGÉNÉRÉ

Le plan est un dict JSON riche, consommé par writer.py (génération des chapitres)
puis par critic.py (respect de la structure).

Déterministe : même sujet → même architecture → mêmes aspects (les titres IA
varient, mais la forme de la prière reste stable pour un sujet donné).
"""

import json
import re
import sys
import os

try:
    from core import paths
except ImportError:
    _rac = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.insert(0, _rac)
    from core import paths

from . import architectures
from . import memory
from . import similarity


def _lire_config():
    return paths.lire_config()


def _config_prayer_engine():
    cfg = _lire_config()
    pe = cfg.get("prayer_engine", {}) or {}
    if not isinstance(pe, dict):
        pe = {}
    return pe


def _modele_planner():
    pe = _config_prayer_engine()
    return pe.get("planner_model") or pe.get("modele_plan")
    # défaut : le modèle LLM global (config.fournisseur_llm_modele), géré par llm.appeler_llm


def _appeler_llm(prompt, modele=None, temperature=0.7, max_tokens=1024):
    """Appel LLM robuste (Ollama → OmniRoute), None si échec."""
    try:
        from llm import appeler_llm
    except ImportError:
        sys.path.insert(0, str(paths.MODULES_DIR))
        from llm import appeler_llm
    try:
        return appeler_llm(prompt, modele=modele, temperature=temperature,
                           max_tokens=max_tokens, timeout=180).strip() or None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Recherche réelle (Wikipedia, tolérante)
# ---------------------------------------------------------------------------

def _est_recherche_activee(cfg, override=None):
    if override is not None:
        return bool(override)
    pe = _config_prayer_engine()
    if "recherche" in pe:
        return bool(pe["recherche"])
    return bool(cfg.get("web_research", False))


def rechercher_theme(theme, langue="fr"):
    """Recherche Wikipedia pour un thème biblique. Retourne une liste de
    {titre, snippet, wiki_url}. Vide si pas d'internet / échec."""
    try:
        sys.path.insert(0, str(paths.MODULES_DIR / "brain"))
        from web_research import chercher_wikipedia, est_connecte_internet
        if not est_connecte_internet():
            return []
        query = f"{theme} bible prière" if langue == "fr" else f"{theme} bible prayer"
        results = chercher_wikipedia(query, langue=langue)
        return [{"titre": r.get("title", ""), "snippet": r.get("snippet", ""),
                 "wiki_url": r.get("wiki_url", "")} for r in (results or [])[:2]]
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Génération des titres de chapitres
# ---------------------------------------------------------------------------

def _aspects_pour_nombre(architecture, nb):
    """Adapte la liste des aspects de l'architecture au nombre de chapitres demandé.
    Si nb > nb d'aspects, on étend (parties 2, approfondissement, application) ;
    si nb < nb d'aspects, on prend les nb premiers (le début = le plus important)."""
    aspects = architecture.get("aspects", []) or []
    if nb <= 0:
        return []
    if nb <= len(aspects):
        return aspects[:nb]
    # Étendre : on répète les aspects de façon relancée
    resultat = list(aspects)
    extensions = [
        "approfondir {a} dans sa vie",
        "{a} : y revenir avec persévérance",
        "mettre {a} en pratique au quotidien",
        "{a} : un pas de plus vers Dieu",
        "porter {a} devant Dieu avec confiance",
        "{a} : la promesse qui s'y rattache",
    ]
    i = 0
    while len(resultat) < nb:
        base = aspects[i % len(aspects)]
        ext = extensions[(len(resultat) // len(aspects)) % len(extensions)]
        resultat.append(ext.format(a=base))
        i += 1
    return resultat[:nb]


def _titres_fallback(sujet, aspects, architecture):
    """Titres déterministes quand l'IA n'est pas disponible : à partir des aspects
    de l'architecture, sans jamais y injecter de date ni de mention automatique."""
    titres = []
    for i, aspect in enumerate(aspects, 1):
        a = aspect.strip().strip(".,")
        if a:
            t = a[0].upper() + a[1:]
            titres.append({"titre": t, "aspect": a})
    return titres


def _prompt_titres(sujet, architecture, nb, langue, contexte_anti_redite, directives):
    langue_nom = "français" if langue == "fr" else "anglais"
    aspects = "\n".join(f"- {a}" for a in architecture.get("aspects", [])[:nb])
    directives_str = ""
    if directives:
        if isinstance(directives, str):
            directives_str = f"\nDIRECTIVES DE L'UTILISATEUR (respecte-les absolument) :\n{directives.strip()}"
        elif isinstance(directives, dict):
            directives_str = "\nDIRECTIVES DE L'UTILISATEUR (respecte-les absolument) :\n"
            for k, v in directives.items():
                directives_str += f"- {k}: {v}\n"
    if langue == "fr":
        return f"""Tu es un auteur chretien protestant qui structure une priere longue.

SUJET DE LA PRIERE : {sujet}
ARCHITECTURE CHOISIE : {architecture.get('nom')} — {architecture.get('objectif')}
ASPECTS QUE LES CHAPITRES DOIVENT COUVRIR (dans l'ordre, sans les melanger) :
{aspects}
NOMBRE DE CHAPITRES : {nb}
{contexte_anti_redite}
{directives_str}

Cree {nb} titres de chapitres COURTS, HUMAINS, qui couvrent chacun UN aspect
distinct, dans l'ordre ci-dessus, et qui forment UNE SEULE priere continue.
- Interdit : dates, "automatique", "profil", "IA", "communauté".
- Les titres doivent etre des intentions de priere, pas des titres de vidéo.

Reponds UNIQUEMENT avec un JSON valide :
{{"chapitres": [{{"titre": "Titre 1", "aspect": "aspect couvert"}}, {{"titre": "Titre 2", "aspect": "aspect couvert"}}]}}"""
    return f"""You are a Protestant Christian author structuring a long prayer.

PRAYER SUBJECT : {sujet}
ARCHITECTURE : {architecture.get('nom')} — {architecture.get('objectif')}
ASPECTS TO COVER (in order) :
{aspects}
NUMBER OF CHAPTERS : {nb}
{contexte_anti_redite}
{directives_str}

Create {nb} SHORT, HUMAN chapter titles, each covering ONE distinct aspect in the
order above, forming ONE continuous prayer.
- Forbidden: dates, "automatic", "profile", "AI", "community".
Reply ONLY with valid JSON:
{{"chapitres": [{{"titre": "Title 1", "aspect": "aspect covered"}}, {{"titre": "Title 2", "aspect": "aspect covered"}}]}}"""


def _generer_titres_ia(sujet, architecture, nb, langue, contexte_anti_redite, directives, modele):
    """Titres via le LLM planner. Retourne une liste de {titre, aspect} ou None."""
    prompt = _prompt_titres(sujet, architecture, nb, langue, contexte_anti_redite, directives)
    reponse = _appeler_llm(prompt, modele=modele, temperature=0.7, max_tokens=1200)
    if not reponse:
        return None
    try:
        m = re.search(r"\{.*\}", reponse, re.DOTALL)
        if not m:
            return None
        data = json.loads(m.group())
        chapitres = data.get("chapitres", [])
        if not isinstance(chapitres, list):
            return None
        resultat = []
        for ch in chapitres:
            if isinstance(ch, dict) and ch.get("titre"):
                resultat.append({
                    "titre": str(ch["titre"]).strip(),
                    "aspect": str(ch.get("aspect", "")).strip(),
                })
        return resultat or None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Plan final
# ---------------------------------------------------------------------------

def construire_plan(sujet, nb_chapitres, type_contenu="priere", langue="fr",
                    profil_id="prayer", directives=None, recherche=None, modele=None,
                    essai=0):
    """
    Construit le plan complet d'une prière longue.

    Returns:
        dict plan :
            {sujet, architecture (id+nom+objectif), langue, type_contenu,
             chapitres: [{id, titre, aspect, recherche:[{titre,snippet,wiki_url}]}],
             meta: {moteur, modele, nb_chapitres, rejet_similarite, notes}}
    """
    cfg = _lire_config()
    pe = _config_prayer_engine()

    if not modele:
        modele = _modele_planner()

    architecture = architectures.choisir_architecture(sujet or "priere")
    aspects = _aspects_pour_nombre(architecture, max(1, nb_chapitres))

    # Anti-redite : contexte des prières passées injecté dans le prompt
    ctx = memory.contexte_anti_redite(profil_id, nb=int(pe.get("memoire_contexte", 5)))

    # Titres IA, sinon fallback déterministe
    titres = _generer_titres_ia(sujet, architecture, len(aspects), langue, ctx,
                                directives, modele)
    if not titres:
        titres = _titres_fallback(sujet, aspects, architecture)

    # Déduplication interne (deux titres quasi identiques = rejet local)
    deja = []
    dedupe = []
    for t in titres:
        trop, _, _ = similarity.titre_trop_proche(t["titre"], deja, seuil=0.80)
        if not trop:
            dedupe.append(t)
            deja.append(t["titre"])
        # sinon : on l'écarte (le nombre de chapitres final s'ajuste)
    titres = dedupe or titres[:1]

    # Rejet par similarité avec les plans passés (une régénération max)
    seuil_plan = float(pe.get("seuils", {}).get("plan_contre_plan", 0.55)
                       if isinstance(pe.get("seuils"), dict) else 0.55)
    plans_passes = memory.plans_passes(profil_id)
    proche, _, score = similarity.plan_trop_proche(
        [t["titre"] for t in titres], plans_passes, seuil=seuil_plan)

    notes = []
    if proche and essai == 0:
        notes.append(f"plan trop proche d'un plan passé (score {score}) — régénération")
        return construire_plan(sujet, nb_chapitres, type_contenu, langue, profil_id,
                               directives, recherche, modele, essai=1)
    if proche:
        notes.append(f"plan proche d'un plan passé (score {score}) accepté après 2 essais")
    else:
        notes.append("plan original (aucun conflit de similarité)")

    # Recherche réelle par chapitre (tolérante, optionnelle)
    use_recherche = _est_recherche_activee(cfg, recherche)
    chapitres = []
    for i, t in enumerate(titres, 1):
        ch = {
            "id": f"ch{i:02d}",
            "titre": t["titre"],
            "aspect": t.get("aspect", ""),
            "recherche": [],
        }
        if use_recherche:
            theme = t.get("aspect") or t["titre"]
            ch["recherche"] = rechercher_theme(theme, langue)
        chapitres.append(ch)

    plan = {
        "sujet": sujet,
        "architecture": {
            "id": architecture["id"],
            "nom": architecture["nom"],
            "objectif": architecture["objectif"],
            "style_ouverture": architecture["style_ouverture"],
            "style_cloture": architecture["style_cloture"],
            "thematique": architecture["thematique"],
        },
        "langue": langue,
        "type_contenu": type_contenu,
        "chapitres": chapitres,
        "meta": {
            "moteur": "prayer-engine",
            "modele_plan": modele or "defaut",
            "nb_chapitres": len(chapitres),
            "recherche_activee": use_recherche,
            "notes": notes,
            "genere_le": None,  # rempli par l'appelant si besoin
        },
    }
    return plan


def plan_test(sujet="La paix du cœur", nb_chapitres=5, langue="fr"):
    """
    Plan 100% déterministe, SANS LLM ni internet — pour les tests / --test-prayer.
    """
    architecture = architectures.choisir_architecture(sujet)
    aspects = _aspects_pour_nombre(architecture, nb_chapitres)
    titres = _titres_fallback(sujet, aspects, architecture)
    return {
        "sujet": sujet,
        "architecture": {"id": architecture["id"], "nom": architecture["nom"],
                         "objectif": architecture["objectif"]},
        "langue": langue,
        "type_contenu": "priere",
        "chapitres": [{"id": f"ch{i:02d}", "titre": t["titre"], "aspect": t["aspect"],
                       "recherche": []} for i, t in enumerate(titres, 1)],
        "meta": {"moteur": "prayer-engine-test", "nb_chapitres": len(titres),
                 "recherche_activee": False, "notes": ["plan de test déterministe"]},
    }
