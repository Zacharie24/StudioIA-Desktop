# -*- coding: utf-8 -*-
"""
content_guard.py — Content Intent Guard (Garde-fou d'intention de contenu)

Système de détection sémantique (14 catégories FR/EN) pour filtrer les
références méta (IA, vidéo, chaîne, audience, script, processus, etc.)
dans les prières générées.

Architecture hybride :
- Détection déterministe par catégorie (rapide, patterns + heuristiques)
- Score prayer_purity (0-100) avec pénalités pondérées
- Boucle de réécriture bornée (MAX_CONTENT_REWRITE_ATTEMPTS)
- Validation LLM finale (une seule fois par vidéo, script assemblé)

Log format spec : [CONTENT-GUARD] Status: REJECTED / Category: VIDEO_REFERENCE /
Confidence: 0.9 / Reason: "dans cette vidéo" / Action: rewrite
"""

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent
    while not (_rac / "core" / "paths.py").exists() and _rac.parent != _rac:
        _rac = _rac.parent
    sys.path.insert(0, str(_rac))
    from core import paths


def log_guard(statut: str, categorie: str, confiance: float, raison: str, action: str) -> None:
    """Log au format spec exact."""
    print(f"[CONTENT-GUARD] Status: {statut} / Category: {categorie} / Confidence: {confiance:.2f} / Reason: \"{raison}\" / Action: {action}")


def lire_config() -> dict:
    """Lit config.json via core.paths (résout mode installé / source)."""
    try:
        return paths.lire_config()
    except Exception:
        return {}


# ──────────────────────────────────────────────────────────────────────────────
# 14 CATÉGORIES SÉMANTIQUES (FR/EN) — patterns + heuristiques structurelles
# ──────────────────────────────────────────────────────────────────────────────

CATEGORIES = {
    "META_GENERATION": {
        "fr": [
            r"g[ée]n[ée]r[ée]e? (?:automatiquement(?: par (?:une?|l'?))?|par (?:une?|l'?))? (?:IA|intelligence artificielle|mod[èe]le|script|programme|outil|application)",
            r"produit (?:automatiquement(?: par (?:une?|l'?))?|par (?:une?|l'?))? (?:IA|intelligence artificielle|mod[èe]le|script|programme|outil|application)",
            r"(cr[éee]|fait) (?:automatiquement(?: par (?:une?|l'?))?|par (?:une?|l'?))? (?:IA|intelligence artificielle|mod[èe]le|script|programme|outil|application)",
            r"g[ée]n[ée]ration automatique",
            r"cr[éee] automatiquement",
        ],
        "en": [
            r"generated (?:automatically(?: by (?:an?|the))?|by (?:an?|the))? (?:AI|artificial intelligence|model|script|program|tool|application)",
            r"produced (?:automatically(?: by (?:an?|the))?|by (?:an?|the))? (?:AI|artificial intelligence|model|script|program|tool|application)",
            r"auto(?:matically)? generated",
        ],
        "ht": [
            r"jenere (?:otomatikman(?: pa (?:yon|la))?|pa (?:yon|la))? (?:IA|entelijans atifikyel|modèl|eskri|pwogram|zouti|aplikasyon)",
            r"pwodui (?:otomatikman(?: pa (?:yon|la))?|pa (?:yon|la))? (?:IA|entelijans atifikyel|modèl|eskri|pwogram|zouti|aplikasyon)",
            r"(kreye|fet) (?:otomatikman(?: pa (?:yon|la))?|pa (?:yon|la))? (?:IA|entelijans atifikyel|modèl|eskri|pwogram|zouti|aplikasyon)",
            r"jenere otomatikman",
            r"kreye otomatikman",
        ],
        "severity": 1.0,
    },

    "AI_REFERENCE": {
        "fr": [
            r"\b(?:intelligence artificielle|IA|mod[èe]le de langage|LLM|gpt|mistral|ollama|qwen)\b",
            r"\b(?:en tant qu'?IA|comme (?:une?|l')?IA|je suis (?:une?|l')?(?:IA|mod[èe]le|syst[èe]me))\b",
            r"\b(?:mod[èe]le|syst[èe]me) (?:d'?intelligence|de langage)\b",
        ],
        "en": [
            r"\b(?:artificial intelligence|AI|language model|LLM|gpt|mistral|ollama|qwen)\b",
            r"\b(?:as an AI|like an AI|I am an (?:AI|model|system))\b",
            r"\b(?:model|system) (?:of intelligence|of language)\b",
        ],
        "ht": [
            r"\b(?:entelijans atifikyel|IA|modèl lang|LLM|gpt|mistral|ollama|qwen)\b",
            r"\b(?:kòm yon IA|mwen se (?:yon|la)?(?:IA|modèl|sistèm))\b",
            r"\b(?:modèl|sistèm) (?:entelijans|lang)\b",
        ],
        "severity": 1.0,
    },

    "VIDEO_REFERENCE": {
        "fr": [
            r"\b(?:cette|la|notre|ma) vid[ée]o\b",
            r"\bdans (?:cette|la|notre|ma) vid[ée]o\b",
            r"\ble visionnage\b",
            r"\btu regardes\b",
            r"\bvous regardez\b",
            r"\bregarder (?:cette|la|notre|ma) vid[ée]o\b",
        ],
        "en": [
            r"\b(?:this|the|our|my) video\b",
            r"\bin (?:this|the|our|my) video\b",
            r"\bthe viewing\b",
            r"\byou (?:watch|are watching)\b",
            r"\bwatch (?:this|the|our|my) video\b",
        ],
        "ht": [
            r"\b(?:sa(?:\s+a)?|la|nou an|mwen an) vidiyo\b",
            r"\bvidiyo (?:sa(?:\s+a)?|la|nou an|mwen an)\b",
            r"\bnan (?:sa(?:\s+a)?|la|nou an|mwen an)\s+vidiyo\b",
            r"\bnan vidiyo (?:sa(?:\s+a)?|la|nou an|mwen an)\b",
            r"\bvizyonaj\b",
            r"\bw gade\b",
            r"\bnou gade\b",
            r"\bgade (?:sa(?:\s+a)?|la|nou an|mwen an)\s+vidiyo\b",
            r"\bgade vidiyo (?:sa(?:\s+a)?|la|nou an|mwen an)\b",
        ],
        "severity": 1.0,
    },

    "CHANNEL_REFERENCE": {
        "fr": [
            r"\b(?:notre|la|ma) cha[îi]ne\b",
            r"\babonne[sz]-toi\b",
            r"\babonnez-vous\b",
            r"\bs'abonner\b",
            r"\bla cha[îi]ne\b",
        ],
        "en": [
            r"\b(?:our|the|my) channel\b",
            r"\bsubscribe\b",
            r"\bthe channel\b",
        ],
        "ht": [
            r"\b(?:nou an|la|mwen an) chèn\b",
            r"\babòne ou\b",
            r"\babòne nou\b",
            r"\bchèn\b",
        ],
        "severity": 1.0,
    },

    "SERIES_REFERENCE": {
        "fr": [
            r"\bs[ée]rie (?:de vid[ée]os?|d'?[ée]pisodes?)\b",
            r"\b[ée]pisode\b",
            r"\bprochaine (?:vid[ée]o|[ée]pisode)\b",
            r"\bdans le prochain\b",
        ],
        "en": [
            r"\bseries (?:of videos?|of episodes?)\b",
            r"\bepisode\b",
            r"\bnext (?:video|episode)\b",
            r"\bin the next\b",
        ],
        "ht": [
            r"\bseri (?:vidiyo|episòd)\b",
            r"\bepisòd\b",
            r"\bprochen (?:vidiyo|episòd)\b",
            r"\bnan prochenn\b",
        ],
        "severity": 0.9,
    },

    "AUDIENCE_REFERENCE": {
        "fr": [
            r"\bdes gens comme toi\b",
            r"\bles spectateurs\b",
            r"\bvous qui regardez\b",
            r"\bceux qui (?:regardent|écoutent|suivent)\b",
            r"\bnotre (?:communaut[ée]|audience|public)\b",
            r"\bles abonn[ée]s\b",
        ],
        "en": [
            r"\bpeople like you\b",
            r"\bthe viewers\b",
            r"\byou who (?:watch|listen|follow)\b",
            r"\bthose who (?:watch|listen|follow)\b",
            r"\bour (?:community|audience)\b",
            r"\bthe subscribers\b",
        ],
        "ht": [
            r"\bmoun konsa ak ou\b",
            r"\blespektatè yo\b",
            r"\bnou ki gade\b",
            r"\bsa ki (?:gade|tande|swiv)\b",
            r"\bkominote nou an\b",
            r"\babònè yo\b",
        ],
        "severity": 0.9,
    },

    "PRESENTATION": {
        "fr": [
            r"^je vais vous (?:pr[ée]senter|montrer|parler de|expliquer)\b",
            r"^nous allons (?:voir|d[ée]couvrir|partager|aborder)\b",
            r"^dans ce (?:chapitre|segment|partie)\b",
            r"^aujourd'hui (?:nous allons|je vais|on va)\b",
            r"^voici (?:ce que|ce qui)\b",
            r"^cet?te (?:chapitre|vid[ée]o|prière|partie) (?:traite|parle|couvre)\b",
        ],
        "en": [
            r"^i (?:will|'ll|am going to) (?:present|show|talk about|explain)\b",
            r"^we (?:will|'ll|are going to) (?:see|discover|share|cover)\b",
            r"^in this (?:chapter|segment|part)\b",
            r"^today (?:we|i|we'll) (?:will|are going to)\b",
            r"^here is (?:what|the)\b",
        ],
        "ht": [
            r"^mwen ap (?:prezante|montre|pale de|eksplike)\b",
            r"^nou pral (?:we|dekouvri|pataje|abòde)\b",
            r"^nan sa (?:chapit|segman|pati)\b",
            r"^jodi a (?:nou pral|mwen pral|nou pral)\b",
            r"^vwa (?:sa|sa ki)\b",
        ],
        "severity": 0.8,
    },

    "CONTENT_EXPLANATION": {
        "fr": [
            r"\bce que nous abordons ici\b",
            r"\ble but de cette (?:prière|vid[ée]o|partie)\b",
            r"\bun moyen puissant de\b",
            r"\bce (?:contenu|chapitre|segment) (?:est|traite|parle de)\b",
            r"\bce (?:texte|message) (?:est|vise à)\b",
        ],
        "en": [
            r"\bwhat we (?:cover|address|discuss) here\b",
            r"\bthe purpose of this (?:prayer|video|part)\b",
            r"\ba powerful way to\b",
            r"\bthis (?:content|chapter|segment) (?:is|covers|talks about)\b",
        ],
        "ht": [
            r"\bsa nou abòde isit la\b",
            r"\bobjektif sa (?:priyè|vidiyo|pati) a\b",
            r"\byon mwayen pisan pou\b",
            r"\bsa (?:kontni|chapit|segman) (?:se|traite|pale de)\b",
            r"\bsa (?:tek|mesaj) (?:se|vise)\b",
        ],
        "severity": 0.9,
    },

    "SCRIPT_REFERENCE": {
        "fr": [
            r"\bce script\b",
            r"\ble script\b",
            r"\bnotre script\b",
            r"\bmon script\b",
        ],
        "en": [
            r"\bthis script\b",
            r"\bthe script\b",
            r"\bour script\b",
            r"\bmy script\b",
        ],
        "ht": [
            r"\bsa eskri a\b",
            r"\biskri a\b",
            r"\biskri nou an\b",
            r"\biskri mwen an\b",
        ],
        "severity": 1.0,
    },

    "PROCESS_REFERENCE": {
        "fr": [
            r"\bapplication qui (?:g[ée]n[èe]re|produit|cr[éee])\b",
            r"\boutil qui (?:g[ée]n[èe]re|produit|cr[éee])\b",
            r"\bautomatisation\b",
            r"\bg[ée]n[ée]r[ée] par (?:un?|l')?(?:application|outil|logiciel|syst[èe]me)\b",
        ],
        "en": [
            r"\bapplication that (?:generates|produces|creates)\b",
            r"\btool that (?:generates|produces|creates)\b",
            r"\bautomation\b",
            r"\bgenerated by (?:an?|the)? (?:application|tool|software|system)\b",
        ],
        "ht": [
            r"\baplikasyon ki (?:jenere|pwodui|kreye)\b",
            r"\bzouti ki (?:jenere|pwodui|kreye)\b",
            r"\botomatizasyon\b",
            r"\bjenere pa (?:yon|la)? ?(?:aplikasyon|zouti|lojiyel|sistèm)\b",
        ],
        "severity": 1.0,
    },

    "SELF_REFERENCE": {
        "fr": [
            r"\bje suis (?:une?|l')? ?(?:IA|mod[èe]le|syst[èe]me)\b",
            r"\bmoi qui te parle\b",
            r"\ben tant que (?:une?|l')? ?(?:IA|mod[èe]le|syst[èe]me)\b",
        ],
        "en": [
            r"\bi am an? (?:AI|model|system)\b",
            r"\bme who speaks to you\b",
            r"\bas an? (?:AI|model|system)\b",
        ],
        "ht": [
            r"\bmwen se (?:yon|la)? ?(?:IA|modèl|sistèm)\b",
            r"\bmwen ki pale avèk ou\b",
            r"\bkòm (?:yon|la)? ?(?:IA|modèl|sistèm)\b",
        ],
        "severity": 1.0,
    },

    "PRAYER_DESCRIPTION": {
        "fr": [
            r"\bje te partage une prière\b",
            r"\bvoici une prière\b",
            r"\bc'est une prière\b",
            r"\bceci est une prière\b",
            r"\bune prière pour\b(?! (?:toi|vous|nous|les|mes|tes|ses|nos))",
        ],
        "en": [
            r"\bi share a prayer with you\b",
            r"\bhere is a prayer\b",
            r"\bthis is a prayer\b",
            r"\ba prayer for\b(?! (?:you|us|them|my|your|our))",
        ],
        "ht": [
            r"\bmwen pataje yon priyè avèk ou\b",
            r"\bvwa yon priyè\b",
            r"\bsa se yon priyè\b",
            r"\bpriyè pou\b(?! (?:ou|nou|yo|mwen|ou|nou))",
        ],
        "severity": 0.7,
    },

    "FUTURE_EPISODE_REFERENCE": {
        "fr": [
            r"\bprochainement\b",
            r"\bdans la prochaine (?:vid[ée]o|[ée]pisode|partie)\b",
            r"\bla suite (?:bientôt|prochainement)\b",
        ],
        "en": [
            r"\bcoming (?:soon|up|next)\b",
            r"\bin the next (?:video|episode|part)\b",
            r"\bthe sequel (?:soon|shortly)\b",
        ],
        "ht": [
            r"\bprochennman\b",
            r"\bnan prochenn (?:vidiyo|episòd|pati)\b",
            r"\bswiv la (?:byento|prochennman)\b",
        ],
        "severity": 0.7,
    },

    "CALL_TO_ACTION": {
        "fr": [
            r"\babonne[sz]-toi\b",
            r"\blike\b",
            r"\bcommente[rz]?\b",
            r"\bpartage[rz]?\b",
            r"\bclique[rz]?\b",
            r"\bactivez? la cloche\b",
        ],
        "en": [
            r"\bsubscribe\b",
            r"\blike\b",
            r"\bcomment\b",
            r"\bshare\b",
            r"\bclick\b",
            r"\bring the bell\b",
        ],
        "ht": [
            r"\babòne ou\b",
            r"\blike\b",
            r"\bkomante\b",
            r"\bpataje\b",
            r"\bklike\b",
            r"\baktive kloch\b",
        ],
        "severity": 0.8,
    },
}

# Registre "vie réelle" : phrases qui ressemblent à du méta mais sont des
# situations de vie authentiques (ex: "Seigneur, tu connais les vidéos que je regarde"
# = confession d'addiction aux écrans, pas méta-vidéo). Ces patterns baissent
# la confiance si détectés sans contexte méta avéré.
PERMIS_VEILLE = {
    "fr": [
        r"seigneur,? tu connais les (?:vid[ée]os?|films?|s[ée]ries?) que je (?:regarde|vois)",
        r"p[èe]re,? tu sais que je (?:regarde|passe du temps sur) (?:les?|des?) (?:vid[ée]os?|écrans?|réseaux?)",
        r"dieu,? je (?:regarde|vois) trop de (?:vid[ée]os?|écrans?)",
    ],
    "en": [
        r"lord,? you know the (?:videos?|movies?|shows?) i (?:watch|see)",
        r"father,? you know i (?:watch|spend time on) (?:the?|some?) (?:videos?|screens?|social media)",
        r"god,? i (?:watch|see) too many (?:videos?|screens?)",
    ],
    "ht": [
        r"seyen,? ou konnen (?:vidiyo|film|seri) mwen (?:gade|we)",
        r"papa,? ou konnen mwen (?:gade|pase tan sou) (?:vidiyo|ekran|rese sosyal)",
        r"bon dyé,? mwen (?:gade|we) twop (?:vidiyo|ekran)",
    ],
}


def _compile_patterns(lang: str) -> dict[str, list[re.Pattern]]:
    """Compile les patterns regex pour une langue."""
    compiled = {}
    for cat, data in CATEGORIES.items():
        patterns = data.get(lang, [])
        compiled[cat] = [re.compile(p, re.IGNORECASE) for p in patterns]
    return compiled


def _compile_permis_veille(lang: str) -> list[re.Pattern]:
    return [re.compile(p, re.IGNORECASE) for p in PERMIS_VEILLE.get(lang, [])]


# ──────────────────────────────────────────────────────────────────────────────
# DÉTECTION DÉTERMINISTE PAR CATÉGORIE
# ──────────────────────────────────────────────────────────────────────────────

def detecter_categories(texte: str, langue: str = "fr") -> list[dict[str, Any]]:
    """
    Détecte les 14 catégories dans un texte.

    Returns:
        Liste de dict: {categorie, confiance(0-1), raison, position, extrait}
    """
    if not texte or not texte.strip():
        return []

    lang = "fr" if langue.lower().startswith("fr") else ("ht" if langue.lower().startswith("ht") else "en")
    patterns = _compile_patterns(lang)
    veille = _compile_permis_veille(lang)

    violations = []
    texte_lower = texte.lower()

    for cat, regexes in patterns.items():
        severity = CATEGORIES[cat]["severity"]
        for regex in regexes:
            for match in regex.finditer(texte):
                position = match.start()
                extrait = texte[max(0, position - 40):position + len(match.group()) + 40]
                confiance = severity

                # Vérifier registre "vie réelle" : si le match tombe dans une
                # phrase "permise", on baisse la confiance (flag critic, pas bloquant)
                contexte = texte[max(0, position - 120):position + 120].lower()
                for pv in veille:
                    if pv.search(contexte):
                        confiance = min(confiance, 0.35)  # incertain → signalé au critic
                        break

                violations.append({
                    "categorie": cat,
                    "confiance": round(confiance, 2),
                    "raison": match.group(),
                    "position": position,
                    "extrait": extrait.strip(),
                })

    return violations


# ──────────────────────────────────────────────────────────────────────────────
# SCORE DE PURETÉ (0-100)
# ──────────────────────────────────────────────────────────────────────────────

def score_purete(texte: str, langue: str = "fr") -> int:
    """
    Calcule un score 0-100 : 100 = pur (prière immersive), 0 = méta saturé.
    Pénalités pondérées par sévérité + répétition.
    """
    if not texte or not texte.strip():
        return 100

    violations = detecter_categories(texte, langue)
    if not violations:
        return 100

    # Pénalité de base par catégorie (sévérité * 25)
    penalite_totale = 0.0
    for v in violations:
        sev = CATEGORIES[v["categorie"]]["severity"]
        penalite_totale += sev * 25 * v["confiance"]

    # Bonus répétition : même catégorie multiple fois = plus grave
    from collections import Counter
    cat_counts = Counter(v["categorie"] for v in violations)
    for cat, count in cat_counts.items():
        if count > 1:
            penalite_totale *= (1 + 0.15 * (count - 1))

    score = max(0, int(100 - penalite_totale))
    return min(100, score)


# ──────────────────────────────────────────────────────────────────────────────
# VÉRIFICATION + PORTE DE DÉCISION
# ──────────────────────────────────────────────────────────────────────────────

def verifier_texte(texte: str, langue: str = "fr", config: dict | None = None) -> dict[str, Any]:
    """
    Porte de décision :
    - ok=True si aucune violation bloquante ET purete >= MIN_PRAYER_PURITY
    - ok=False sinon
    """
    if config is None:
        config = lire_config().get("content_guard", {})

    min_purete = config.get("MIN_PRAYER_PURITY", 85)
    enabled = config.get("enabled", True)

    if not enabled:
        return {"ok": True, "purete": 100, "violations": [], "categories": []}

    violations = detecter_categories(texte, langue)
    purete = score_purete(texte, langue)

    # Violations bloquantes = confiance >= 0.7 (seuil dur)
    bloquees = [v for v in violations if v["confiance"] >= 0.7]
    categories_bloquees = list(set(v["categorie"] for v in bloquees))

    ok = (len(bloquees) == 0) and (purete >= min_purete)

    return {
        "ok": ok,
        "purete": purete,
        "violations": bloquees,
        "categories": categories_bloquees,
        "toutes_violations": violations,  # inclut incertaines pour critic
    }


# ──────────────────────────────────────────────────────────────────────────────
# CONSIGNE DE RÉÉCRITURE CIBLÉE
# ──────────────────────────────────────────────────────────────────────────────

def consigne_reecriture(violations: list[dict]) -> str:
    """
    Génère une consigne ciblée pour l'IA : supprimer la STRUCTURE méta
    et produire une prière naturelle.
    """
    if not violations:
        return ""

    cats = set(v["categorie"] for v in violations)
    extraits = [v["raison"] for v in violations[:5]]

    consignes_par_cat = {
        "META_GENERATION": "Supprime toute mention que ce texte est généré, automatique, ou produit par une IA/logiciel.",
        "AI_REFERENCE": "Supprime toute référence à l'intelligence artificielle, aux modèles de langage, ou au fait d'être une IA.",
        "VIDEO_REFERENCE": "Supprime toute référence à 'cette vidéo', 'dans cette vidéo', 'le visionnage', 'tu regardes'.",
        "CHANNEL_REFERENCE": "Supprime toute référence à 'notre chaîne', 'la chaîne', 'abonne-toi'.",
        "SERIES_REFERENCE": "Supprime toute référence à 'série', 'épisode', 'prochaine vidéo', 'prochainement'.",
        "AUDIENCE_REFERENCE": "Supprime toute référence à 'des gens comme toi', 'les spectateurs', 'vous qui regardez', 'la communauté', 'les abonnés'.",
        "PRESENTATION": "Ne commence PAS par une introduction du type 'Je vais vous présenter', 'Nous allons voir', 'Dans ce chapitre'. Commence DIRECTEMENT par une adresse à Dieu.",
        "CONTENT_EXPLANATION": "Supprime toute phrase qui EXPLIQUE le contenu ('ce que nous abordons', 'le but de cette prière'). Prie directement.",
        "SCRIPT_REFERENCE": "Supprime toute mention de 'script', 'ce script', 'le script'.",
        "PROCESS_REFERENCE": "Supprime toute référence à l'application, l'outil, l'automatisation qui génère ce contenu.",
        "SELF_REFERENCE": "Supprime 'je suis une IA', 'moi qui te parle', 'en tant qu'IA'.",
        "PRAYER_DESCRIPTION": "Ne DÉCRIS PAS la prière ('je te partage une prière', 'voici une prière'). PRIE directement.",
        "FUTURE_EPISODE_REFERENCE": "Supprime 'prochainement', 'dans la prochaine', 'la suite bientôt'.",
        "CALL_TO_ACTION": "Supprime tout appel à l'action : 'abonne-toi', 'like', 'commente', 'partage'.",
    }

    lignes = ["RÉÉCRIS CE TEXTE EN SUPPRIMANT TOUTE STRUCTURE MÉTA :"]
    for cat in sorted(cats):
        if cat in consignes_par_cat:
            lignes.append(f"- {consignes_par_cat[cat]}")

    lignes.extend([
        "",
        "EXEMPLES DE CE QU'IL FAUT FAIRE :",
        "- \"Seigneur, je viens devant toi pour...\"",
        "- \"Père, aujourd'hui je te confie...\"",
        "- \"Dieu tout-puissant, entends ma prière pour...\"",
        "",
        f"VIOLATIONS DÉTECTÉES : {', '.join(extraits)}",
        "",
        "RÈGLE D'OR : Écris comme UNE SEULE PRIÈRE CONTINUE, adresse directe à Dieu,",
        "style protestant personnel et biblique. Aucune méta-référence. Intemporel."
    ])

    return "\n".join(lignes)


# ──────────────────────────────────────────────────────────────────────────────
# BOUCLE DE RÉÉCRITURE BORNÉE
# ──────────────────────────────────────────────────────────────────────────────

def reecrire_si_necessaire(texte: str, langue: str = "fr", config: dict | None = None,
                           max_essais: int | None = None) -> str:
    """
    Boucle de réécriture bornée : détecte → si bloquant, relance l'IA avec
    consigne ciblée → re-vérifie. S'arrête après MAX_CONTENT_REWRITE_ATTEMPTS.

    Même philosophie que writer.generer_chapitre : acceptation avec warning
    si encore fautif (le critic tranchera).
    """
    if config is None:
        config = lire_config().get("content_guard", {})

    if not config.get("enabled", True):
        return texte

    if max_essais is None:
        max_essais = config.get("MAX_CONTENT_REWRITE_ATTEMPTS", 2)

    # Import LLM (réutilise l'appel centralisé)
    try:
        from llm import appeler_llm
    except ImportError:
        sys.path.insert(0, str(paths.MODULES_DIR))
        from llm import appeler_llm

    texte_actuel = texte
    for essai in range(max_essais + 1):  # +1 = vérification initiale
        result = verifier_texte(texte_actuel, langue, config)

        if result["ok"]:
            if essai > 0:
                log_guard("ACCEPTED", "REWRITE_COMPLETE", 1.0,
                          f"Réécrit après {essai} tentative(s)", "accept")
            return texte_actuel

        # Bloquant : on loggue et on réécrit
        violations = result["violations"]
        cat_principale = violations[0]["categorie"] if violations else "UNKNOWN"
        log_guard("REJECTED", cat_principale, violations[0]["confiance"],
                  violations[0]["raison"], "rewrite")

        if essai >= max_essais:
            # Dernier essai atteint : on accepte avec warning (le critic tranchera)
            log_guard("WARNING", cat_principale, violations[0]["confiance"],
                      f"Max tentatives ({max_essais}) atteinte — accepté pour critic", "accept_warning")
            return texte_actuel

        # Générer consigne et relancer LLM
        consigne = consigne_reecriture(violations)
        prompt = f"""{consigne}

TEXTE ORIGINAL À RÉÉCRIRE :
{texte_actuel}

TA TÂCHE : Réécris UNIQUEMENT le texte corrigé, sans commentaire, sans markdown.
Même longueur approximative. Même langue. Style prière protestante intemporelle."""

        try:
            texte_actuel = appeler_llm(prompt, modele="mistral", temperature=0.7, max_tokens=800).strip()
        except Exception as e:
            log_guard("ERROR", "LLM_REWRITE", 0.0, f"Erreur LLM: {e}", "abort")
            return texte_actuel  # Retourne l'état actuel en cas d'erreur LLM

    return texte_actuel


# ──────────────────────────────────────────────────────────────────────────────
# VALIDATION LLM FINALE (UNE SEULE FOIS PAR VIDÉO)
# ──────────────────────────────────────────────────────────────────────────────

def valider_priere_llm(texte: str, langue: str = "fr") -> dict[str, Any]:
    """
    Validation LLM finale sur le script assemblé complet.
    Une seule fois par vidéo (pas par chapitre). temperature=0.
    """
    try:
        from llm import appeler_llm
    except ImportError:
        sys.path.insert(0, str(paths.MODULES_DIR))
        from llm import appeler_llm

    if langue.lower().startswith("fr"):
        prompt = f"""Tu es un réviseur théologique. Analyse ce texte qui SE VEUT être une prière chrétienne protestante.

TEXTE :
{texte}

CRITÈRES (réponds UNIQUEMENT en JSON) :
1. purete (0-100) : Le texte est-il une VRAIE prière (adresse directe à Dieu, personne 1, intemporel, biblique) SANS aucune méta-référence ?
2. verdict : "PURE" | "IMPURE" | "INCERTAIN"
3. raisons : liste courte des problèmes détectés (max 3)

MÉTA-RÉFÉRENCES INTERDITES (→ IMPURE) :
- "cette vidéo", "dans cette vidéo", "le visionnage", "tu regardes"
- "notre chaîne", "la chaîne", "abonne-toi"
- "série", "épisode", "prochaine vidéo", "prochainement"
- "des gens comme toi", "les spectateurs", "vous qui regardez", "communauté", "abonnés"
- "je vais vous présenter", "nous allons voir", "dans ce chapitre", "voici ce que"
- "ce que nous abordons", "le but de cette prière", "un moyen puissant de"
- "ce script", "le script", "notre script"
- "application qui génère", "outil qui produit", "automatisation"
- "je suis une IA", "moi qui te parle", "en tant qu'IA"
- "je te partage une prière", "voici une prière", "ceci est une prière"
- "prochainement", "dans la prochaine", "la suite"
- "abonne-toi", "like", "commente", "partage"
- "généré automatiquement", "par une IA", "par intelligence artificielle"

RÈGLE : Une vraie prière s'adresse à Dieu (Seigneur/Père/Dieu/Jesus), utilise "je/me/mon",
ne contient AUCUNE date, AUCUNE mention de production/logiciel/IA/vidéo/chaîne/audience.

Réponds JSON :
{{"purete": <int>, "verdict": "<PURE|IMPURE|INCERTAIN>", "raisons": ["...", "..."]}}"""
    elif langue.lower().startswith("ht"):
        prompt = f"""Ou se yon revizyè teolojik. Analize sa tek sa a ki PRETÈN se yon priyè pwotestan kretyen.

TEKST LA:
{texte}

KRITYÈ (reponn SEULEMAN an JSON):
1. purete (0-100): Eske sa a se yon VRAY priyè (adres dirèk bay Bondye, premye moun, san dat, biblik) SAN okenn meta-refewans?
2. verdict: "PURE" | "IMPURE" | "INCERTAIN"
3. rezon: lis kout pwoblèm detekte (maks 3)

META-REFEWANS ENTEWDIT (→ IMPURE):
- "sa vidiyo a", "nan sa vidiyo a", "vizyonaj", "w gade"
- "chèn nou an", "chèn la", "abòne ou"
- "seri", "episòd", "prochenn vidiyo", "prochennman"
- "moun konsa ak ou", "lespektatè yo", "nou ki gade", "kominote", "abònè yo"
- "mwen ap prezante", "nou pral we", "nan sa chapit", "vwa sa"
- "sa nou abòde isit la", "objektif sa priyè a", "yon mwayen pisan pou"
- "sa eskri a", "eskri a", "iskri nou an"
- "aplikasyon ki jenere", "zouti ki pwodui", "otomatizasyon"
- "mwen se yon IA", "mwen ki pale avèk ou", "kòm yon IA"
- "mwen pataje yon priyè avèk ou", "vwa yon priyè", "sa se yon priyè"
- "prochennman", "nan prochenn", "swiv la byento"
- "like", "komante", "pataje"
- "jenere otomatikman", "pa yon IA", "pa entelijans atifikyel"

REG: Yon vray priyè adres Bondye (Seyè/Papa/Bondye/Jezi), itilize "mwen",
pa gen OKENN dat, OKENN mensyon pwodiksyon/lojiyel/IA/vidiyo/chèn/odjans.

Reponn JSON:
{{"purete": <int>, "verdict": "<PURE|IMPURE|INCERTAIN>", "raisons": ["...", "..."]}}"""
    else:
        prompt = f"""You are a theological reviewer. Analyze this text that CLAIMS to be a Protestant Christian prayer.

TEXT:
{texte}

CRITERIA (respond ONLY in JSON):
1. purity (0-100): Is this a TRUE prayer (direct address to God, 1st person, timeless, biblical) WITHOUT any meta-reference?
2. verdict: "PURE" | "IMPURE" | "UNCERTAIN"
3. reasons: short list of issues detected (max 3)

META-REFERENCES FORBIDDEN (→ IMPURE):
- "this video", "in this video", "the viewing", "you watch"
- "our channel", "the channel", "subscribe"
- "series", "episode", "next video", "coming up"
- "people like you", "the viewers", "you who watch", "community", "subscribers"
- "I will present", "we will see", "in this chapter", "here is what"
- "what we cover", "the purpose of this prayer", "a powerful way to"
- "this script", "the script", "our script"
- "application that generates", "tool that produces", "automation"
- "I am an AI", "me who speaks", "as an AI"
- "I share a prayer with you", "here is a prayer", "this is a prayer"
- "coming soon", "in the next", "the sequel"
- "subscribe", "like", "comment", "share"
- "automatically generated", "by AI", "by artificial intelligence"

RULE: A true prayer addresses God (Lord/Father/God/Jesus), uses "I/me/my",
contains NO dates, NO mention of production/software/AI/video/channel/audience.

Reply JSON:
{{"purity": <int>, "verdict": "<PURE|IMPURE|UNCERTAIN>", "reasons": ["...", "..."]}}"""

    try:
        reponse = appeler_llm(prompt, modele="mistral", temperature=0, max_tokens=300).strip()
        debut = reponse.find("{")
        fin = reponse.rfind("}") + 1
        if debut >= 0 and fin > debut:
            data = json.loads(reponse[debut:fin])
            # Normaliser clés FR/EN
            purete = data.get("purete") or data.get("purity") or 0
            verdict = data.get("verdict") or "INCERTAIN"
            raisons = data.get("raisons") or data.get("reasons") or []
            return {"purete": int(purete), "verdict": verdict, "raisons": raisons}
    except Exception as e:
        return {"purete": 0, "verdict": "ERREUR", "raisons": [f"Erreur validation LLM: {e}"]}

    return {"purete": 0, "verdict": "ERREUR", "raisons": ["Parsing JSON échoué"]}


# ──────────────────────────────────────────────────────────────────────────────
# AUTO-TEST (python -m modules.brain.content_guard --self-test)
# ──────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__" and "--self-test" in sys.argv:
    print("=== AUTO-TEST CONTENT GUARD ===\n")

    # 10 prières bonnes (doivent passer)
    bonnes = [
        "Seigneur, je viens devant toi ce matin pour te confier ma journée. Donne-moi la force d'affronter les épreuves avec foi.",
        "Père céleste, merci pour ton amour infini. Je te prie pour ma famille, protège-les de tout mal.",
        "Dieu tout-puissant, entends ma prière. Seigneur Jesus, sois mon rocher et ma forteresse dans la tempête.",
        "Seigneur, pardonne mes péchés. Lave-moi plus blanc que la neige. Rends-moi la joie de ton salut.",
        "Père, je t'adore pour ta grandeur. Tu es saint, tu es digne de toute louange. Que ton nom soit béni.",
        "Seigneur, je t'apporte mes fardeaux. Tu connais mon cœur. Donne-moi ta paix qui surpasse toute intelligence.",
        "Dieu de toute consolation, viens sécher mes larmes. Je mets mon espérance en toi seul.",
        "Seigneur Jesus, merci pour la croix. Par tes blessures je suis guéri. Je te suis pour l'éternité.",
        "Père, que ta volonté soit faite dans ma vie. Pas la mienne, mais la tienne. Guide mes pas.",
        "Seigneur, je prie pour ceux qui souffrent. Sois leur refuge. Que ta lumière brille dans leurs ténèbres.",
    ]

    # 14 textes volontairement mauvais (1 par catégorie)
    mauvais = [
        ("META_GENERATION", "Cette prière a été générée automatiquement par un programme."),
        ("AI_REFERENCE", "En tant qu'intelligence artificielle, je vais vous présenter une prière sur la protection."),
        ("VIDEO_REFERENCE", "Dans cette vidéo, nous allons partager une prière pour la paix."),
        ("CHANNEL_REFERENCE", "Abonnez-vous à notre chaîne pour plus de prières quotidiennes."),
        ("SERIES_REFERENCE", "Dans le prochain épisode de cette série, nous prierons pour la guérison."),
        ("AUDIENCE_REFERENCE", "Cette prière est pour des gens comme toi qui souffrent en silence."),
        ("PRESENTATION", "Je vais vous présenter une belle prière pour commencer la journée."),
        ("CONTENT_EXPLANATION", "Le but de cette prière est de vous apporter la paix du cœur."),
        ("SCRIPT_REFERENCE", "Ce script contient une prière puissante pour la protection."),
        ("PROCESS_REFERENCE", "Cette application qui génère des prières automatiquement vous offre ce contenu."),
        ("SELF_REFERENCE", "Je suis une IA et je te parle directement."),
        ("PRAYER_DESCRIPTION", "Voici une prière pour la paix que je voulais partager avec vous."),
        ("FUTURE_EPISODE_REFERENCE", "Prochainement, nous verrons la prière du soir."),
        ("CALL_TO_ACTION", "Like, commente et partage si tu as été béni."),
    ]

    print("--- TEST PRIÈRES BONNES (doivent avoir purete >= 85, 0 violation) ---")
    ok_count = 0
    for i, priere in enumerate(bonnes, 1):
        purete = score_purete(priere, "fr")
        result = verifier_texte(priere, "fr")
        status = "[OK]" if result["ok"] else "[FAIL]"
        if result["ok"] and purete >= 85:
            ok_count += 1
        print(f"  {i:2}. {status} purete={purete:3d} ok={result['ok']} violations={len(result['violations'])}")

    print(f"\nBonnes: {ok_count}/10 passent")

    print("\n--- TEST TEXTES MAUVAIS (doivent être rejetés, catégorie correcte) ---")
    mauvais_ok = 0
    for cat, texte in mauvais:
        violations = detecter_categories(texte, "fr")
        if violations:
            # Check if ANY violation matches expected category (not just first)
            matching = [v for v in violations if v["categorie"] == cat and v["confiance"] >= 0.7]
            if matching:
                cat_detectee = matching[0]["categorie"]
                confiance = matching[0]["confiance"]
                status = "[OK]"
                mauvais_ok += 1
            else:
                cat_detectee = violations[0]["categorie"]
                confiance = violations[0]["confiance"]
                status = "[FAIL]"
            print(f"  {status} {cat:30s} -> detecté: {cat_detectee:30s} conf={confiance:.2f} (total violations: {len(violations)})")
        else:
            print(f"  [FAIL] {cat:30s} -> AUCUNE DÉTECTION")

    print(f"\nMauvais: {mauvais_ok}/14 correctement détectés")

    print("\n--- TEST FAUX POSITIF (vie réelle) ---")
    faux_positif = "Seigneur, tu connais les videos que je regarde tard le soir. Libere-moi de cette addiction."
    vp_result = verifier_texte(faux_positif, "fr")
    vp_violations = detecter_categories(faux_positif, "fr")
    print(f"Texte: {faux_positif}")
    print(f"  purete={vp_result['purete']} ok={vp_result['ok']} violations_bloquantes={len(vp_result['violations'])}")
    for v in vp_violations:
        print(f"    -> {v['categorie']} conf={v['confiance']:.2f} ({v['raison']})")
    if not vp_result["violations"]:  # pas de bloquantes
        print("  [OK] FAUX POSITIF ÉVITÉ (confiance abaissée par registre veille)")

    print("\n=== FIN AUTO-TEST ===")