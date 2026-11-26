# -*- coding: utf-8 -*-
"""
Style d'immersion pastorale pour les prières générées (shorts + longues).

But : chaque prière doit être DIFFÉRENTE, plonger celui qui écoute DANS LA
SCÈNE, et lui apporter une foi renforcée. On construit une "posture de pasteur"
par vidéo :
- POSTURE DE PASTEUR (toujours) : autorité douce, compassion, foi, on "entre
  dans la scène" pour que celui qui écoute ressente tout.
- INTRO IMMERSIVE (parfois) : ex. « Ferme les yeux en cet instant pour recevoir
  cette bénédiction... » puis on prie.
- RÉPÉTITION GUIDÉE (parfois) : faire répéter à celui qui écoute une parole avec
  conviction dans son cœur (réconfort ou motivation).
- OUTRO DE BÉNÉDICTION (toujours) : faire des souhaits / déposer une bénédiction
  sur celui qui écoute.

Le tirage est DÉTERMINISTE par une graine (sujet ou sujet+titre) : une même
vidéo garde la même structure (cohérence entre chapitres d'une longue), deux
vidéos différentes obtiennent presque toujours des structures différentes.
"""

import hashlib
import random


def _graine(texte):
    """Hash stable (md5) d'une chaine -> entier. Reproducible d'un run a l'autre."""
    return int(hashlib.md5(texte.encode("utf-8")).hexdigest()[:8], 16)


# ---------------------------------------------------------------------------
# Blocs de consignes (FR)
# ---------------------------------------------------------------------------

_POSTURE_FR = """ENTRE DANS LA PEAU D'UN PASTEUR :
- Parle comme un pasteur devant son assemblée, avec autorité douce, compassion et foi.
- ENTRE DANS LA SCÈNE : ressens ce que ressent celui qui écoute (la nuit, la peine, le doute, l'attente, la joie) et vis-le à sa place.
- Fais RESSENTIR chaque mot : décris les sensations, l'émotion, la présence de Dieu, pour que celui qui écoute se sente vraiment dans la scène.
- Chaque prière doit lui apporter une foi PLUS FORTE et de l'espérance."""

_INTROS_FR = [
    """OUVERTURE IMMERSIVE : commence par « Ferme les yeux en cet instant pour recevoir cette bénédiction... », laisse un temps de silence, puis commence à prier.""",
    """OUVERTURE IMMERSIVE : commence par « Pose ta main sur ton cœur et respire doucement... Seigneur, nous voici devant toi. », puis prie.""",
    """OUVERTURE IMMERSIVE : commence en décrivant la scène où se trouve celui qui écoute (la nuit, le silence, la peine, l'attente) puis entre naturellement dans la prière.""",
    """OUVERTURE IMMERSIVE : commence par une question qui interpelle (« Combien de fois as-tu prié sans savoir si Dieu t'entendait ? ») puis entre dans la prière avec foi.""",
]

_REPETITIONS_FR = [
    """RÉPÉTITION GUIDÉE (réconfort) : à un moment, invite celui qui écoute à répéter avec toi, avec conviction dans son cœur, une parole de réconfort (ex. « Je ne suis pas seul, Dieu est avec moi »). Fais-le répéter au moins une fois.""",
    """RÉPÉTITION GUIDÉE (motivation) : à un moment, invite celui qui écoute à répéter avec conviction dans son cœur une parole de motivation (ex. « Je suis fort, Dieu me fortifie »). Fais-le répéter au moins une fois.""",
    """RÉPÉTITION GUIDÉE (foi) : à un moment, invite celui qui écoute à répéter avec conviction une déclaration de foi (ex. « Je crois, Seigneur, augmente ma foi »). Fais-le répéter au moins une fois.""",
]

_OUTROS_FR = [
    """OUTRO DE BÉNÉDICTION : termine en faisant des SOUHAITS pour celui qui écoute : bénis-le personnellement (lui, sa famille, sa nuit, sa journée, sa maison), et dépose une bénédiction concrète sur lui avant de clore.""",
    """OUTRO DE BÉNÉDICTION : termine en bénissant celui qui écoute et en lui souhaitant la paix, la protection et une foi grandissante. Clos avec une note d'espérance.""",
    """OUTRO DE BÉNÉDICTION : termine en déclarant une bénédiction sur celui qui écoute (paix, santé, provision, foi) et en l'encourageant à garder cette parole dans son cœur toute la journée (ou la nuit).""",
]


# ---------------------------------------------------------------------------
# Blocs de consignes (EN)
# ---------------------------------------------------------------------------

_POSTURE_EN = """STEP INTO THE ROLE OF A PASTOR:
- Speak like a pastor before his congregation, with gentle authority, compassion and faith.
- STEP INTO THE SCENE: feel what the listener feels (the night, the pain, the doubt, the waiting, the joy) and live it in their place.
- Make every word FELT: describe the sensations, the emotion, God's presence, so the listener truly feels inside the scene.
- Every prayer must give them STRONGER faith and hope."""

_INTROS_EN = [
    """IMMERSIVE OPENING: begin with « Close your eyes right now to receive this blessing... », leave a moment of silence, then start praying.""",
    """IMMERSIVE OPENING: begin with « Place your hand on your heart and breathe slowly... Lord, here we are before you. », then pray.""",
    """IMMERSIVE OPENING: begin by describing the scene where the listener is (the night, the silence, the pain, the waiting) then move naturally into the prayer.""",
    """IMMERSIVE OPENING: begin with a striking question (« How many times have you prayed without knowing if God heard you? ») then move into the prayer with faith.""",
]

_REPETITIONS_EN = [
    """GUIDED REPETITION (comfort): at some point, invite the listener to repeat after you, with conviction in their heart, a word of comfort (e.g. « I am not alone, God is with me »). Have them repeat at least once.""",
    """GUIDED REPETITION (motivation): at some point, invite the listener to repeat with conviction in their heart a word of motivation (e.g. « I am strong, God strengthens me »). Have them repeat at least once.""",
    """GUIDED REPETITION (faith): at some point, invite the listener to repeat with conviction a declaration of faith (e.g. « I believe, Lord, increase my faith »). Have them repeat at least once.""",
]

_OUTROS_EN = [
    """BLESSING OUTRO: end by making WISHES for the listener: bless them personally (them, their family, their night, their day, their home), and place a concrete blessing on them before closing.""",
    """BLESSING OUTRO: end by blessing the listener and wishing them peace, protection and growing faith. Close on a note of hope.""",
    """BLESSING OUTRO: end by declaring a blessing over the listener (peace, health, provision, faith) and encouraging them to keep this word in their heart all day (or night).""",
]


# ---------------------------------------------------------------------------
# Sélection déterministe + construction
# ---------------------------------------------------------------------------

def _choisir(graine, decalage, liste):
    """Choix stable dans une liste a partir de la graine (decalage pour
    decoreller les differents tirages d'une meme video)."""
    return liste[(graine >> decalage) % len(liste)]


def bloc_style_pasteur(cle, langue="fr"):
    """
    Construit le bloc de consignes complet pour UNE video (short ou longue),
    de maniere deterministe a partir de `cle` (sujet, ou sujet+titre pour les
    shorts). Le bloc varie donc d'une video a l'autre.

    Retourne un texte de consignes a injecter dans le prompt, ou "" si vide.
    """
    g = _graine(cle)

    if langue == "en":
        posture, intros, repets, outros = _POSTURE_EN, _INTROS_EN, _REPETITIONS_EN, _OUTROS_EN
    else:
        posture, intros, repets, outros = _POSTURE_FR, _INTROS_FR, _REPETITIONS_FR, _OUTROS_FR

    # Tirage des elements (deterministe par cle)
    avec_intro = ((g >> 4) & 1) == 1          # intro immersive dans ~1 video sur 2
    avec_repet = ((g >> 5) & 1) == 1          # repetition guidee dans ~1 video sur 2
    intro = _choisir(g, 8, intros)
    repet = _choisir(g, 12, repets)
    outro = _choisir(g, 16, outros)

    lignes = [posture]
    if avec_intro:
        lignes.append(intro)
    if avec_repet:
        lignes.append(repet)
    lignes.append(outro)
    return "\n\n".join(lignes)


def bloc_style_pasteur_long(cle, numero, total, langue="fr"):
    """
    Bloc adapte a la position dans une longue video :
    - chapitre 1   : posture + intro immersive (toujours, pour bien entrer dans la scene)
    - dernier chap : posture + outro de benediction (toujours, pour faire des souhaits)
    - autres       : posture + parfois une repetition guidee (reconfort/motivation)
    Le tirage reste deterministe par `cle` (le sujet) : coherent entre chapitres.
    """
    g = _graine(cle)

    if langue == "en":
        posture, intros, repets, outros = _POSTURE_EN, _INTROS_EN, _REPETITIONS_EN, _OUTROS_EN
    else:
        posture, intros, repets, outros = _POSTURE_FR, _INTROS_FR, _REPETITIONS_FR, _OUTROS_FR

    if numero == 1:
        intro = _choisir(g, 8, intros)
        return f"{posture}\n\n{intro}"
    if numero >= total:
        outro = _choisir(g, 16, outros)
        return f"{posture}\n\n{outro}"
    # chapitres intermediaires : repetition guidee dans ~1 sur 3
    if ((g >> 5) & 1) == 1:
        repet = _choisir(g, 12, repets)
        return f"{posture}\n\n{repet}"
    return posture
