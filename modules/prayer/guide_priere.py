# -*- coding: utf-8 -*-
"""
guide_priere.py — Guide de prière.

Principes que toute prière générée doit respecter : comment prier, ce qu'une
prière doit contenir, ce qui doit être répété (avec intention) ou jamais répété.
Injecté dans les prompts de génération (vidéos longues + shorts) pour que
chaque prière soit conforme ET différente des autres.

Doc lisible par l'utilisateur : docs/guide-priere.md
"""

# ---------------------------------------------------------------------------
# Principes (FR)
# ---------------------------------------------------------------------------

PRINCIPES_PRIERE_FR = """GUIDE DE PRIERE (regles absolues a respecter) :

COMMENT PRIER :
- Prie DIRECTEMENT a Dieu, a la premiere personne, comme on parle a un Pere aimant : sincere, simple, sans phrases pompeuses.
- Prie avec le CŒUR : nomme les choses concretes (la peine, le doute, l'attente, la joie, le besoin precis) plutot que des generalites.
- Style protestant : personnel, biblique, intercessoire (on prie aussi pour les autres).

CE QU'UNE PRIERE DOIT RESPECTER :
- Commencer par s'adresser a Dieu (Seigneur, Pere, Dieu, Jesus) avec naturel, sans artifices.
- Interceder : porter devant Dieu les besoins des autres, y compris les personnes nommees.
- Apporter de l'esperance : celui qui ecoute doit finir avec PLUS de foi et de paix.
- Se terminer par une benediction ou une note d'esperance.

CE QUI DOIT ETRE REPETE (avec intention) :
- L'Amen, dit avec conviction.
- La benediction finale sur celui qui ecoute.
- Une parole de foi ou de reconfort que celui qui ecoute peut repeter dans son cœur.

CE QUI NE DOIT JAMAIS ETRE REPETE :
- Les memes phrases d'intro d'une video a l'autre.
- Les formules toutes faites et salutations artificielles (« mon cher ami », « chers amis », « bien-aimes »).
- Les appels a l'action YouTube (abonne-toi, like, partage, commente).
- Les remerciements generiques qui sonnent faux."""

# ---------------------------------------------------------------------------
# Principes (EN)
# ---------------------------------------------------------------------------

PRINCIPES_PRIERE_EN = """PRAYER GUIDE (absolute rules to follow):

HOW TO PRAY :
- Pray DIRECTLY to God, in the first person, like speaking to a loving Father : sincere, simple, without pompous phrases.
- Pray with the HEART : name concrete things (pain, doubt, waiting, joy, the specific need) instead of generalities.
- Protestant style : personal, biblical, intercessory (praying also for others).

WHAT A PRAYER MUST RESPECT :
- Begin by addressing God (Lord, Father, God, Jesus) naturally, without artifices.
- Intercede : bring before God the needs of others, including named people.
- Bring hope : the listener must finish with MORE faith and peace.
- End with a blessing or a note of hope.

WHAT MUST BE REPEATED (with intention) :
- The Amen, said with conviction.
- The final blessing over the listener.
- A word of faith or comfort the listener can repeat in their heart.

WHAT MUST NEVER BE REPEATED :
- The same opening phrases from one video to another.
- Artificial formulas and greetings (« my dear friend », « dear friends », « beloved »).
- YouTube calls to action (subscribe, like, share, comment).
- Generic thanks that sound fake."""

# ---------------------------------------------------------------------------
# Formules a eviter (supprimees / interdites dans les prompts et le nettoyage)
# ---------------------------------------------------------------------------

FORMULES_A_EVITER_FR = [
    "mon cher ami", "mon cher(e) ami(e)", "chers amis", "tres cher", "bien-aime",
    "bien-aimes", "mes bien chers", "bonjour cher ami", "bonsoir cher ami",
    "n'oublie pas de t'abonner", "pense a t'abonner", "abonne-toi", "laisse un like",
    "si tu as aime cette video", "n'hesite pas a commenter", "je te partage une priere",
    "voici une priere", "aujourd'hui nous allons voir", "aujourd'hui je vais te parler",
    "dans cette video", "nous allons decouvrir",
]

FORMULES_A_EVITER_EN = [
    "my dear friend", "my dear friends", "dear friends", "beloved", "dearest",
    "don't forget to subscribe", "remember to subscribe", "hit the like button",
    "if you enjoyed this video", "here is a prayer", "today we are going to see",
    "in this video", "we are going to discover", "let's get started",
]

# Ouvertures deja utilisees comme intro immersive (contre-exemples pour le
# chapitre 1 : NE PAS recommencer par ces phrases exactes, inventer une autre).
CONTRE_EXEMPLES_OUVERTURES_FR = [
    "Ferme les yeux en cet instant pour recevoir cette benediction...",
    "Pose ta main sur ton cœur et respire doucement... Seigneur, nous voici devant toi.",
    "Mon cher ami, aujourd'hui je veux te parler de...",
    "Bonjour et bienvenue sur la chaine, aujourd'hui nous allons voir...",
    "Bien-aimes freres et sœurs, en ce jour...",
    "Viens a lui tel que tu es, avec ta fatigue et tes doutes...",
    "Respire lentement, et a chaque expiration depose ce qui pese...",
    "Qu'y a-t-il au fond de ton cœur, la, maintenant ?",
    "Quelle que soit la nuit, l'aube vient de Dieu...",
    "Ferme les yeux et laisse cette priere t'envelopper...",
    "Bonjour a tous et bienvenue, aujourd'hui je vous partage une priere...",
    "En ce jour de grace, nous allons prier pour...",
]

CONTRE_EXEMPLES_OUVERTURES_EN = [
    "Close your eyes right now to receive this blessing...",
    "Place your hand on your heart and breathe slowly... Lord, here we are before you.",
    "My dear friend, today I want to talk to you about...",
    "Welcome to the channel, today we are going to see...",
    "Beloved brothers and sisters, in this day...",
    "Come to him as you are, with your weariness and your doubts...",
    "Breathe slowly, and with each breath release what weighs on you...",
    "What is at the bottom of your heart, right now?",
    "Whatever the night, the dawn comes from God...",
    "Close your eyes and let this prayer wrap around you...",
    "Hello everyone and welcome, today I am sharing a prayer with you...",
    "On this day of grace, we are going to pray for...",
]


def formules_a_eviter(langue="fr"):
    """Liste des formules interdites (texte unique a injecter dans le prompt)."""
    if langue == "en":
        return ", ".join(f"« {f} »" for f in FORMULES_A_EVITER_EN)
    return ", ".join(f"« {f} »" for f in FORMULES_A_EVITER_FR)


def bloc_guide(langue="fr", numero=None):
    """
    Bloc consignes du guide de priere, injectable dans un prompt de generation.

    Args:
        langue: "fr" ou "en"
        numero: numero du chapitre (1 = ajoute les contre-exemples d'ouvertures)
    """
    principes = PRINCIPES_PRIERE_FR if langue != "en" else PRINCIPES_PRIERE_EN
    formules = formules_a_eviter(langue)
    bloc = [principes, f"FORMULES INTERDITES (ne jamais les ecrire) : {formules}."]
    if numero == 1:
        if langue == "en":
            exemples = CONTRE_EXEMPLES_OUVERTURES_EN
        else:
            exemples = CONTRE_EXEMPLES_OUVERTURES_FR
        bloc.append(
            "OUVERTURE DU CHAPITRE 1 — CONTRE-EXEMPLES : ne recommence JAMAIS par "
            "ces phrases (elles ont deja ete utilisees), invente une ouverture "
            "nouvelle et naturelle :\n- " + "\n- ".join(exemples)
        )
    return "\n\n".join(bloc)
