# -*- coding: utf-8 -*-
"""
modules/lang — Chaîne de validation de la langue française.

    protect_refs     : protège références bibliques + balises SSML
    french_language  : FrenchLanguageEngine (corriger / verifier)
    french_critic    : FrenchGrammarCritic (note + confiance, sortie JSON)

Import :
    from modules.lang.french_language import FrenchLanguageEngine
    from modules.lang.french_critic import FrenchGrammarCritic
"""

from . import protect_refs
from . import french_language
from . import french_critic
from .french_language import FrenchLanguageEngine
from .french_critic import FrenchGrammarCritic

__all__ = ["protect_refs", "french_language", "french_critic",
           "FrenchLanguageEngine", "FrenchGrammarCritic"]
