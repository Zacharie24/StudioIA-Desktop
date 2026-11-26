# -*- coding: utf-8 -*-
"""
french_language.py — FrenchLanguageEngine : correcteur de langue française
pour les textes générés par l'IA (prières longues + shorts).

Ce moteur enchaîne, dans l'ordre :
    1. protection des références bibliques et balises SSML (protect_refs)
    2. orthographe + anglais-fuyant → français (spelling_corrector)
    3. grammaire heuristique ciblée (patterns français, cf. ci-dessous)
    4. restauration des références/balises protégées

Grammaire heuristique (conservative, ZÉRO faux positif assumé) :
    A. « je te pries / je te donnes »  → « je te prie / je te donne »
       (verbe en -es après « je » = 2e personne → erreur)
    B. « tu me protège / tu me garde » → « tu me protèges / tu me gardes »
       (verbe -er en -e après « tu » + pronom → il faut -es)
    C. « vous me protège » → « vous me protégez » (il faut -ez, avec gestion
       de la bascule d'accent : la forme « vous » prend « é », pas « è »)
    D. subjonctif après déclencheur : « afin que je peux » → « afin que je puisse »
       (« peux/veux/dois/fais » après afin que / pour que / avant que / bien que /
       il faut que / fais que / de sorte que)

LanguageTool (correcteur grammatical réel) est tenté si présent ET si Java est
installé ; sinon on reste en heuristique (confiance faible, jamais bloquant).

Interface publique :
    FrenchLanguageEngine().corriger(texte) -> str
    FrenchLanguageEngine().verifier(texte)  -> {erreurs, correct, texte_corrige}
"""

import os
import re
import sys

try:
    from core import paths
except ImportError:
    _rac = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.insert(0, _rac)
    from core import paths

from . import protect_refs


# ---------------------------------------------------------------------------
# Règles de grammaire heuristique (pattern, message, suggestion)
# ---------------------------------------------------------------------------

def _fabriquer_subjonctif():
    """Règle D : tableau (pronoun, indicatif) -> subjonctif."""
    table = {
        ("je", "peux"): "je puisse", ("tu", "peux"): "tu puisses",
        ("il", "peut"): "il puisse", ("elle", "peut"): "elle puisse",
        ("on", "peut"): "on puisse", ("nous", "pouvons"): "nous puissions",
        ("vous", "pouvez"): "vous puissiez", ("ils", "peuvent"): "ils puissent",
        ("elles", "peuvent"): "elles puissent",
        ("je", "veux"): "je veuille", ("tu", "veux"): "tu veuilles",
        ("il", "veut"): "il veuille", ("elle", "veut"): "elle veuille",
        ("on", "veut"): "on veuille", ("nous", "voulons"): "nous voulions",
        ("vous", "voulez"): "vous vouliez", ("ils", "veulent"): "ils veuillent",
        ("elles", "veulent"): "elles veuillent",
        ("je", "dois"): "je doive", ("tu", "dois"): "tu doives",
        ("il", "doit"): "il doive", ("elle", "doit"): "elle doive",
        ("on", "doit"): "on doive", ("nous", "devons"): "nous devions",
        ("vous", "devez"): "vous deviez",
        ("je", "fais"): "je fasse", ("tu", "fais"): "tu fasses",
        ("il", "fait"): "il fasse", ("elle", "fait"): "elle fasse",
        ("on", "fait"): "on fasse", ("nous", "faisons"): "nous fassions",
        ("vous", "faites"): "vous fassiez", ("ils", "font"): "ils fassent",
        ("elles", "font"): "elles fassent",
    }
    triggers = r"afin que|pour que|avant que|bien que|il faut que|fais que|de sorte que"
    regles = []
    for (pron, verbe), subj in table.items():
        pat = re.compile(r"(" + triggers + r")\s+" + re.escape(pron) + r"\s+"
                         + re.escape(verbe) + r"\b", re.IGNORECASE)
        regles.append({
            "type": "subjonctif",
            "pattern": pat,
            "remplacement": lambda m, subj=subj: m.group(1) + " " + subj,
            "message": f"subjonctif requis après « {triggers.split('|')[0]} »",
            "suggestion": subj,
        })
    return regles


# A. « je te pries » -> « je te prie » (verbe en -es = 2e personne)
_RE_JE_ES = re.compile(r"\bje\s+(?:me|te|nous|vous|le|la|les|t')\s+(\w+)es\b",
                       re.IGNORECASE)
# B. « tu me protège » -> « tu me protèges » (il faut -es)
_RE_TU_E = re.compile(r"\btu\s+(?:me|te|nous|vous|le|la|les)\s+(\w+)e\b",
                      re.IGNORECASE)
# C. « vous me protège » -> « vous me protégez » (il faut -ez)
_RE_VOUS_E = re.compile(r"\bvous\s+(?:me|te|nous|vous|le|la|les)\s+(\w+)e\b",
                        re.IGNORECASE)

# Bascule d'accent des verbes en -éger/-éner… : la 3e personne prend È, mais
# la 2e personne du pluriel reprend É (« vous protégez », pas « protégez »).
# Liste des cas fréquents en prière ; les autres verbes accentués sont laissés
# intacts (mieux vaut ne pas corriger que corriger faux).
_VOUS_BASCULE_ACCENT = {
    "protège": "protégez", "espère": "espérez", "règne": "régnez",
    "cède": "cédez", "répète": "répétez", "précède": "précédez",
    "suggère": "suggérez", "achève": "achevez", "mène": "menez",
    "pèse": "pesez", "sèche": "séchez", "règle": "réglez",
}


def _forme_vous(verbe):
    """Forme correcte du « vous » pour un verbe en -e (ou None si incertain)."""
    if verbe in _VOUS_BASCULE_ACCENT:
        return _VOUS_BASCULE_ACCENT[verbe]
    if any(a in verbe for a in "èé"):
        return None  # accent inconnu → ne pas risquer une fausse correction
    return verbe + "z"


def _repl_vous(m):
    verbe = m.group(1) + "e"  # le verbe complet (avec le « e » final)
    nouveau = _forme_vous(verbe)
    if nouveau is None:
        return m.group(0)  # laisser tel quel
    prefixe = m.group(0)[:len(m.group(0)) - len(verbe)]
    return prefixe + nouveau


_RULES_MAIN = [
    {"type": "je_es", "pattern": _RE_JE_ES, "message": "verbe conjugué à la 2e personne alors que le sujet est « je »",
     "suggestion": "retirer le « s » final"},
    {"type": "tu_e", "pattern": _RE_TU_E, "message": "verbe du 1er groupe sans « s » après « tu »",
     "suggestion": "ajouter un « s » final"},
    {"type": "vous_e", "pattern": _RE_VOUS_E, "message": "verbe du 1er groupe à la 3e personne alors que le sujet est « vous »",
     "suggestion": "terminer par « ez »"},
]

_RULES_SUBJONCTIF = _fabriquer_subjonctif()


def detecter_erreurs_grammaire(texte):
    """
    Détection heuristique d'erreurs de grammaire française.

    Returns:
        list[dict] : [{type, message, suggestion, contexte, position}]
    """
    if not texte:
        return []
    erreurs = []
    for r in _RULES_MAIN:
        for m in r["pattern"].finditer(texte):
            erreurs.append({
                "type": r["type"],
                "message": r["message"],
                "suggestion": r["suggestion"],
                "contexte": texte[max(0, m.start() - 25):m.end() + 25],
                "position": m.start(),
            })
    for r in _RULES_SUBJONCTIF:
        for m in r["pattern"].finditer(texte):
            erreurs.append({
                "type": "subjonctif",
                "message": r["message"],
                "suggestion": r["suggestion"],
                "contexte": texte[max(0, m.start() - 25):m.end() + 25],
                "position": m.start(),
            })
    return erreurs


def corriger_grammaire(texte):
    """Applique les corrections heuristiques (conservatives) sur un texte."""
    if not texte:
        return texte

    # A. je + verbe-es -> je + verbe-e
    def repl_a(m):
        return m.group(0)[:-1]  # retire le « s » final
    texte = _RE_JE_ES.sub(repl_a, texte)

    # B. tu + verbe-e -> tu + verbe-es (ajoute le « s » manquant)
    texte = _RE_TU_E.sub(lambda m: m.group(0) + "s", texte)

    # C. vous + verbe-e -> vous + verbe-ez (avec bascule d'accent gérée)
    texte = _RE_VOUS_E.sub(_repl_vous, texte)

    # D. subjonctif (le remplacement injecte la forme correcte)
    for r in _RULES_SUBJONCTIF:
        texte = r["pattern"].sub(r["remplacement"], texte)

    return texte


# ---------------------------------------------------------------------------
# FrenchLanguageEngine
# ---------------------------------------------------------------------------

def _languagetool_disponible():
    """LanguageTool réel utilisable ? (nécessite Python java + JRE installé)."""
    try:
        import language_tool_python  # noqa: F401
        if not _java_present():
            return False
        return True
    except Exception:
        return False


def _java_present():
    import shutil
    return bool(shutil.which("java"))


class FrenchLanguageEngine:
    """
    Correcteur français complet pour les textes générés.
    Enchaîne : protection -> orthographe/anglais -> grammaire -> restauration.
    """

    def __init__(self, langue="fr", use_languagetool=None):
        self.langue = langue
        # LanguageTool est lourd (~500 Mo) et requiert Java : on ne l'active
        # que si explicitement demandé dans la config prayer_engine.
        if use_languagetool is None:
            try:
                pe = paths.lire_config().get("prayer_engine", {}) or {}
                use_languagetool = bool(pe.get("grammaire_languagetool", False))
            except Exception:
                use_languagetool = False
        self.use_languagetool = bool(use_languagetool) and _languagetool_disponible()
        self._lt = None

    # -- orthographe (spelling_corrector) --------------------------------
    @staticmethod
    def _orthographe(texte):
        try:
            sys.path.insert(0, str(paths.MODULES_DIR / "brain"))
            from spelling_corrector import corriger_texte
            return corriger_texte(texte)
        except Exception:
            return texte

    # -- LanguageTool (optionnel, nécessite Java) -------------------------
    def _corriger_lt(self, texte):
        if not self.use_languagetool:
            return texte, []
        try:
            if self._lt is None:
                import language_tool_python
                self._lt = language_tool_python.LanguageTool("fr")
            matches = self._lt.check(texte)
            corrige = language_tool_python.utils.correct(texte, matches)
            return corrige, matches
        except Exception:
            return texte, []

    # -- API publique ----------------------------------------------------
    def corriger(self, texte):
        """Correction complète (protection -> ortho -> grammaire -> restauration)."""
        if not texte or self.langue != "fr":
            return texte
        protege, pieces = protect_refs.proteger(texte)
        protege = self._orthographe(protege)
        protege = corriger_grammaire(protege)
        if self.use_languagetool:
            protege, _ = self._corriger_lt(protege)
        return protect_refs.restaurer(protege, pieces)

    def verifier(self, texte):
        """Détecte les erreurs (orthographe + grammaire) sans les corriger."""
        if not texte or self.langue != "fr":
            return {"erreurs": [], "correct": True, "texte_corrige": texte}
        erreurs = []
        # Orthographe (via le correcteur existant)
        try:
            sys.path.insert(0, str(paths.MODULES_DIR / "brain"))
            from spelling_corrector import verifier_chapitre
            for e in verifier_chapitre(texte).get("erreurs", []) or []:
                if str(e.get("mot", "")).lower() == str(e.get("correct", "")).lower():
                    continue  # mapping sans changement (« paix » → « paix ») = non-erreur
                erreurs.append({
                    "type": "orthographe",
                    "message": f"« {e.get('mot')} » → « {e.get('correct')} »",
                    "suggestion": e.get("correct"),
                    "contexte": e.get("contexte", ""),
                    "position": e.get("position", 0),
                })
        except Exception:
            pass
        # Mots hors vocabulaire (hallucinations IA, bascule en anglais)
        try:
            from .lexique import mots_suspects
            for s in mots_suspects(texte, self.langue):
                erreurs.append({
                    "type": "hors_lexique",
                    "message": s["raison"],
                    "suggestion": None,
                    "contexte": texte[max(0, s["position"] - 25):s["position"] + 25],
                    "position": s["position"],
                })
        except Exception:
            pass
        # Grammaire heuristique
        erreurs += detecter_erreurs_grammaire(texte)
        erreurs = _dedupe(erreurs)
        return {
            "erreurs": erreurs,
            "correct": len(erreurs) == 0,
            "texte_corrige": self.corriger(texte),
        }


def _dedupe(erreurs):
    """Élimine les doublons de position + type."""
    vus = set()
    propres = []
    for e in erreurs:
        cle = (e.get("position"), e.get("type"))
        if cle in vus:
            continue
        vus.add(cle)
        propres.append(e)
    return propres
