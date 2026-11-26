# -*- coding: utf-8 -*-
"""
french_critic.py — FrenchGrammarCritic : critique grammaticale d'un texte
français avec sortie JSON et seuil de confiance.

Il fournit ce que le PrayerCritic attend (cf. critic._score_grammaire) :
    critic.critiquer(texte) -> {
        "note": 0..1, "confiance": 0..1, "detail": str, "erreurs": [ ... ]
    }

Confiance :
    - 1.0 si un correcteur grammatical RÉEL (LanguageTool) est opérationnel
      (nécessite Java installé — sinon LanguageTool échoue au chargement).
    - 0.6 en heuristique seule (règles déterministes du FrenchLanguageEngine).
    Jamais bloquant : le PrayerCritic ne régénère pas sur la grammaire
    (« révisions ciblées ») — cette dimension est signalée, pas exécutée.
"""

import os
import sys

try:
    from core import paths
except ImportError:
    _rac = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.insert(0, _rac)
    from core import paths

from . import french_language
from . import protect_refs


def _languagetool_actif():
    try:
        cfg = paths.lire_config()
        pe = cfg.get("prayer_engine", {}) or {}
        return bool(pe.get("grammaire_languagetool", False))
    except Exception:
        return False


class FrenchGrammarCritic:
    """
    Critique grammaticale d'un texte français (note 0..1 + confiance).

    Exemple :
        c = FrenchGrammarCritic()
        r = c.critiquer("Je te pries de me protège Seigneur almighty.")
        # r = {"note": 0.84, "confiance": 0.6, "detail": "3 erreur(s)...",
        #      "erreurs": [...]}
    """

    def __init__(self, langue="fr"):
        self.langue = langue
        # LanguageTool opérationnel ? (config activée ET Java présent)
        self._moteur_reel = bool(_languagetool_actif()
                                 and french_language._languagetool_disponible())

    # -- cœur ------------------------------------------------------------
    def critiquer(self, texte):
        if self.langue != "fr" or not texte:
            return {"note": 1.0, "confiance": 0.4, "detail": "non applicable",
                    "erreurs": []}

        erreurs = self._trouver_erreurs(texte)

        # Note : chaque erreur coûte 8 points (0.08).
        note = max(0.0, 1.0 - 0.08 * len(erreurs))
        confiance = 1.0 if self._moteur_reel else 0.6

        if erreurs:
            detail = f"{len(erreurs)} erreur(s) de grammaire/orthographe détectée(s)"
        else:
            detail = "aucune erreur grammaticale détectée"

        return {
            "note": round(note, 3),
            "confiance": confiance,
            "detail": detail,
            "erreurs": erreurs,
        }

    # -- détection --------------------------------------------------------
    def _trouver_erreurs(self, texte):
        protege, pieces = protect_refs.proteger(texte)
        erreurs = []

        # Orthographe (correcteur réel existant)
        try:
            sys.path.insert(0, str(paths.MODULES_DIR / "brain"))
            from spelling_corrector import verifier_chapitre
            for e in verifier_chapitre(protege).get("erreurs", []) or []:
                if str(e.get("mot", "")).lower() == str(e.get("correct", "")).lower():
                    continue  # mapping sans changement = non-erreur
                erreurs.append({
                    "type": "orthographe",
                    "message": "« %s » → « %s »" % (e.get("mot"), e.get("correct")),
                    "suggestion": e.get("correct"),
                    "position": e.get("position", 0),
                    "contexte": e.get("contexte", ""),
                })
        except Exception:
            pass

        # Mots hors vocabulaire (hallucinations IA, bascule en anglais)
        try:
            from .lexique import mots_suspects
            for s in mots_suspects(protege, "fr"):
                erreurs.append({
                    "type": "hors_lexique",
                    "message": s["raison"],
                    "suggestion": None,
                    "position": s["position"],
                    "contexte": protege[max(0, s["position"] - 25):s["position"] + 25],
                })
        except Exception:
            pass

        # Grammaire heuristique (FrenchLanguageEngine)
        erreurs += french_language.detecter_erreurs_grammaire(protege)

        # LanguageTool réel (si Java présent + config activée)
        if self._moteur_reel:
            try:
                import language_tool_python
                lt = language_tool_python.LanguageTool("fr")
                for m in lt.check(protege)[:30]:
                    erreurs.append({
                        "type": "languagetool",
                        "message": m.message,
                        "suggestion": (m.replacements or [None])[0],
                        "position": m.offset,
                        "contexte": protege[max(0, m.offset - 25):m.offset + 25],
                    })
                lt.close()
            except Exception:
                pass

        erreurs = french_language._dedupe(erreurs)

        # Restaure les références bibliques / balises dans les messages
        for e in erreurs:
            if e.get("message"):
                e["message"] = protect_refs.restaurer(e["message"], pieces)
            if e.get("contexte"):
                e["contexte"] = protect_refs.restaurer(e["contexte"], pieces)
        return erreurs
