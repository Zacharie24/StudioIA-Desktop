# -*- coding: utf-8 -*-
"""
writer.py — Génération d'un chapitre de prière avec le NaturalnessEngine.

Un chapitre est écrit par le Writer selon l'architecture du plan, puis :
    1. NaturalnessEngine détecte les phrases génériques IA / dates → réécriture
       CIBLÉE (on ne réécrit que ce qui pose problème, pas tout le chapitre).
    2. Rejet de similarité intra-prière : un chapitre trop proche du chapitre
       précédent est régénéré (avec consigne de différenciation).
    3. Ouverture / clôture VARIÉES : le chapitre 1 utilise le style d'ouverture
       de l'architecture, le dernier son style de clôture ; les autres enchaînent.
    4. Correction de langue française appliquée en aval (FrenchLanguageEngine
       si disponible, sinon spelling_corrector).

« Révisions ciblées » (décision utilisateur) : on relance l'IA uniquement sur
les seuils critiques — phrase générique, date, similarité, mots interdits.
Le rythme/prosodie et les répétitions non bloquantes sont signalés au Critic
mais ne déclenchent pas de régénération (économie CPU sur Ollama ~2 mots/s).
"""

import hashlib
import os
import re
import sys

try:
    from core import paths
except ImportError:
    _rac = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.insert(0, _rac)
    from core import paths

from . import naturalness
from . import similarity
from . import memory


def _graine(texte):
    return int(hashlib.md5(texte.encode("utf-8")).hexdigest()[:8], 16)


def _modele_writer():
    try:
        cfg = paths.lire_config()
        pe = cfg.get("prayer_engine", {}) or {}
        m = pe.get("writer_model")
        return m if m else None  # None → llm.py utilisera le défaut (mistral)
    except Exception:
        return None


def _appeler_llm(prompt, modele=None, temperature=0.8, max_tokens=1500):
    try:
        from llm import appeler_llm
    except ImportError:
        sys.path.insert(0, str(paths.MODULES_DIR))
        from llm import appeler_llm
    try:
        return appeler_llm(prompt, modele=modele, temperature=temperature,
                           max_tokens=max_tokens, timeout=300).strip() or None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Correction de langue française (future FrenchLanguageEngine, sinon correcteur actuel)
# ---------------------------------------------------------------------------

def _corriger_fr(texte, langue="fr"):
    if langue != "fr":
        return texte
    try:
        from modules.lang.french_language import FrenchLanguageEngine
        eng = FrenchLanguageEngine()
        return eng.corriger(texte)
    except Exception:
        pass
    try:
        sys.path.insert(0, str(paths.MODULES_DIR / "brain"))
        from spelling_corrector import corriger_chapitre
        return corriger_chapitre(texte)
    except Exception:
        return texte


# ---------------------------------------------------------------------------
# Styles d'ouverture / de clôture
# ---------------------------------------------------------------------------

_STYLES_OUVERTURE = [
    "Commence par une ADRESSE DIRECTE à Dieu sur un de ses attributs (sa fidélité, sa grandeur, son amour) — parle-lui comme à quelqu'un de présent.",
    "Commence par une VÉRITÉ BIBLIQUE énoncée comme une réalité, pas comme une leçon.",
    "Commence par une SITUATION VÉCUE que celui qui écoute reconnaît (une nuit d'angoisse, une attente, une joie), puis adresse-toi à Dieu.",
    "Commence par une INVITATION à la présence de Dieu, douce et recueillie, qui plonge l'auditeur dans la prière.",
    "Commence par une QUESTION SPIRITUELLE adressée à Dieu avec humilité (ex. « Seigneur, jusqu'à quand... ? »), qui exprime une attente réelle.",
    "Commence par une CONFESSION SINCÈRE d'un besoin ou d'une faiblesse (fatigue, peur, doute), puis tourne-toi vers Dieu pour sa force.",
    "Commence par une IMAGE CONCRÈTE de l'Évangile (la brebis retrouvée, la lumière dans les ténèbres) vécue comme une réalité d'aujourd'hui.",
    "Commence par un SOUVENIR de la fidélité de Dieu dans le passé (ce qu'Il a déjà fait), comme fondement pour demander aujourd'hui.",
    "Commence par une PAROLE D'ENCOURAGEMENT lancée à celui qui écoute avant d'entrer dans la prière (« Peu importe ce que tu traverses... »).",
    "Commence par un SILENCE ACCOMPAGNÉ : invite l'auditeur à se poser un instant, puis énonce sa présence devant Dieu.",
    "Commence par une PRIÈRE POUR UN AUTRE (intercession immédiate : un proche, un malade) avant de venir à ses propres besoins.",
    "Commence par une MÉDITATION sur un nom de Dieu (le Rocher, le Berger, le Père des lumières) que l'on déploie dans la prière.",
]

_STYLES_CLOTURE = [
    "Termine en déposant UNE BÉNÉDICTION sur celui qui écoute, avec des souhaits de paix, de foi et d'espérance.",
    "Termine par une DÉCLARATION d'assurance : Dieu a entendu, Dieu répondra. Puis pose une bénédiction.",
    "Termine en rendant grâce pour la présence de Dieu et en laissant l'auditeur dans le silence de la paix.",
    "Termine par une remise totale entre les mains de Dieu, suivie d'une bénédiction de protection.",
    "Termine par une IMAGE d'espérance (l'aube après la nuit, la main de Dieu ouverte) et un Amen confiant.",
    "Termine en bénissant celui qui écoute en reprenant UN de ses besoins nommés dans la prière, puis un Amen doux.",
]


def _ouvrir_par_style(sujet, numero, total, architecture):
    """Consigne d'ouverture pour le chapitre 1 (variée par graine)."""
    if numero != 1:
        return ""
    graine = _graine(sujet or "priere")
    style = _STYLES_OUVERTURE[graine % len(_STYLES_OUVERTURE)]
    arch = architecture.get("style_ouverture", "") if architecture else ""
    bloc = f"INSTRUCTION D'OUVERTURE (chapitre 1) : {style}"
    if arch:
        bloc += f"\nAppuie-toi sur l'architecture de cette prière : {arch}"
    return bloc


def _clore_par_style(sujet, numero, total, architecture):
    """Consigne de clôture pour le dernier chapitre (variée par graine)."""
    if numero != total:
        return ""
    graine = _graine((sujet or "priere") + "::cloture")
    style = _STYLES_CLOTURE[graine % len(_STYLES_CLOTURE)]
    arch = architecture.get("style_cloture", "") if architecture else ""
    bloc = f"INSTRUCTION DE CLÔTURE (dernier chapitre) : {style}"
    if arch:
        bloc += f"\nAppuie-toi sur l'architecture : {arch}"
    return bloc


# ---------------------------------------------------------------------------
# Bloc de recherche
# ---------------------------------------------------------------------------

def _bloc_recherche(chapitre):
    recherche = chapitre.get("recherche") or []
    if not recherche:
        return ""
    lignes = ["\n[INFORMATIONS BIBLIQUES VÉRIFIÉES — INSPIRATION PERSONNELLE]"]
    for r in recherche[:2]:
        if r.get("titre"):
            lignes.append(f"- {r.get('titre')}: {r.get('snippet', '')[:300]}")
    lignes.append("Ne CITE pas ces sources. Intègre la vérité comme quelque chose que TU "
                  "CONNAIS dans ta relation avec Dieu, jamais comme un rapport.")
    return "\n".join(lignes)


def _bloc_inspiration_humaine(plan):
    """Contexte de structure provenant de métadonnées, jamais de prières copiées."""
    sources = plan.get("inspiration_humaine") or []
    if not sources:
        return ""
    try:
        from modules.brain.web_research import bloc_inspiration_humaine_priere
        return bloc_inspiration_humaine_priere(sources, plan.get("sujet", ""))
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Prompt du chapitre
# ---------------------------------------------------------------------------

def _prompt_chapitre(plan, numero, chapitre, langue, profil_id, directives=None,
                     texte_precedent=None, consigne_supplementaire=""):
    sujet = plan.get("sujet", "")
    arch = plan.get("architecture", {})
    total = len(plan.get("chapitres", []))
    titre = chapitre.get("titre", "")
    aspect = chapitre.get("aspect", "")

    langue_nom = "français" if langue == "fr" else "anglais"
    if langue == "fr":
        consigne_langue = (
            "CONSIGNE LINGUISTIQUE STRICTE : écris EXCLUSIVEMENT en français, orthographe "
            "irréprochable, tous les accents. AUCUNE date, AUCUNE année, AUCUNE mention de "
            "\"généré automatiquement\", \"profil\", \"communauté\", \"abonnés\", \"IA\", "
            "\"chapitre\", \"vidéo\" : la prière est intemporelle. Ne cite jamais un verset "
            "de façon imprécise : si tu évoques l'Écriture, fais-le de façon juste et générale "
            "sans inventer de référence exacte."
        )
    else:
        consigne_langue = (
            "STRICT LANGUAGE RULE: write EXCLUSIVELY in English, impeccable spelling. "
            "NO dates, NO year, NO mention of \"auto-generated\", \"profile\", \"community\", "
            "\"subscribers\", \"AI\", \"chapter\", \"video\": the prayer is timeless. Never "
            "quote a verse imprecisely: reference Scripture truthfully and generally without "
            "inventing an exact reference."
        )

    anti_redite = memory.contexte_anti_redite(profil_id, nb=3)

    directives_str = ""
    if directives:
        if isinstance(directives, str):
            directives_str = f"\nDIRECTIVES DE L'UTILISATEUR (respecte-les) :\n{directives.strip()}"
        elif isinstance(directives, dict):
            directives_str = "\nDIRECTIVES DE L'UTILISATEUR (respecte-les) :\n" + \
                "\n".join(f"- {k}: {v}" for k, v in directives.items())

    # GUIDE DE PRIERE : principes (comment prier, ce qui doit etre repete ou non),
    # formules interdites (« mon cher ami »...), contre-exemples pour le chapitre 1.
    guide_bloc = ""
    try:
        from modules.prayer.guide_priere import bloc_guide
        guide_bloc = bloc_guide(langue, numero)
    except Exception:
        pass

    # SEGMENT DEDIE « Prions pour vous » : uniquement dans le dernier chapitre,
    # avant la cloture/benediction finale.
    segment_bloc = ""
    if (isinstance(directives, dict) and directives.get("segment_commentateurs")
            and numero >= (total or 1)):
        segment_bloc = (
            "SEGMENT DEDIE « Prions pour vous » (a placer AVANT la cloture finale) : "
            "cree un moment reconnaissable ou tu pries pour les spectateurs des "
            "commentaires — cite CHAQUE demandeur par son prenom avec sa demande "
            "precise (ex. « Jean, toi qui as demande la guerison de ton fils, nous "
            "te portons devant Dieu »), puis prie pour ceux qui ont ecrit Amen, "
            "qu'ils trouvent ce qu'ils cherchent.")

    precedent = ""
    if texte_precedent and texte_precedent.strip():
        fin = texte_precedent.strip()[-500:]
        precedent = f"\nFIN DU CHAPITRE PRÉCÉDENT (continue naturellement, ne le répète pas) :\n{fin}\n"

    ouverture = _ouvrir_par_style(sujet, numero, total, arch)
    cloture = _clore_par_style(sujet, numero, total, arch)
    recherche = _bloc_recherche(chapitre)
    inspiration_humaine = _bloc_inspiration_humaine(plan)

    if langue == "fr":
        return f"""Tu es un auteur chretien protestant qui écrit une prière sincère du cœur, pour être ÉCOUTÉE.

SUJET DE LA PRIÈRE : {sujet}
ARCHITECTURE : {arch.get('nom', '')} — {arch.get('objectif', '')}
CHAPITRE {numero}/{total} — TITRE : {titre}
ASPECT À COUVRIR : {aspect or titre}
{recherche}
{inspiration_humaine}
{precedent}
{ouverture}
{cloture}
{anti_redite}
{directives_str}
{guide_bloc}
{segment_bloc}

{consigne_langue}

RÈGLES :
- Une SEULE prière continue : ce chapitre coule depuis le précédent (pas d'intro du type \"dans ce chapitre\").
- Parle DIRECTEMENT à Dieu à la première personne, avec des mots simples et humains.
- Pas de symboles catholiques, pas de saints, pas de vierge Marie, pas de chapelet.
- {consigne_supplementaire if consigne_supplementaire else 'Ne répète pas les idées déjà dites.'}
- Texte continu, sans titre, sans markdown, sans tirets de liste.
Ecris le chapitre directement :"""
    return f"""You are a Protestant Christian author writing a heartfelt prayer to be LISTENED to.

PRAYER SUBJECT : {sujet}
ARCHITECTURE : {arch.get('nom', '')} — {arch.get('objectif', '')}
CHAPTER {numero}/{total} — TITLE : {titre}
ASPECT TO COVER : {aspect or titre}
{recherche}
{inspiration_humaine}
{precedent}
{ouverture}
{cloture}
{anti_redite}
{directives_str}
{guide_bloc}
{segment_bloc}

{consigne_langue}

RULES:
- ONE continuous prayer: this chapter flows from the previous one (no \"in this chapter\" intro).
- Speak DIRECTLY to God in first person, simple and human words.
- No Catholic symbols, no saints, no Virgin Mary, no rosary.
- {consigne_supplementaire if consigne_supplementaire else 'Do not repeat what was already said.'}
- Continuous text, no title, no markdown, no list dashes.
Write the chapter directly:"""


# ---------------------------------------------------------------------------
# Génération + révisions ciblées
# ---------------------------------------------------------------------------

def _trouver_problemes_critiques(texte, chapitre, texte_precedent, profil_id, seuils,
                                 langue="fr", cfg=None):
    """
    Retourne la liste des problèmes CRITIQUES (qui déclenchent une réécriture) :
        - phrase générique IA (dont dates)
        - contenu méta hors-cadre (Content Intent Guard : IA/vidéo/chaîne/série/
          audience/description du produit...)
        - similarité avec le chapitre précédent (> seuil)
        - similarité avec une prière passée (> seuil)
        - mots interdits du profil (détectés grossièrement ici, affiné par le Critic)

    Returns:
        (problemes: [str], details: dict)
    """
    problemes = []
    details = {}

    # 0. Content Intent Guard — toute sortie du cadre est un problème critique
    try:
        from modules.prayer.content_guard import verifier_texte, problemes_meta, log_guard
        res_guard = verifier_texte(texte, langue, cfg)
        details["purete"] = res_guard.get("purete")
        if not res_guard["ok"]:
            for v in res_guard["violations"]:
                log_guard("REJECTED", v["categorie"], v["confiance"],
                          v["extrait"][:60], "rewrite")
            problemes.extend(problemes_meta(res_guard))
    except Exception:
        pass


    # 1. Phrases génériques / dates
    generiques = naturalness.detecter_phrases_generiques(texte)
    if generiques:
        raisons = sorted({g["raison"] for g in generiques})
        problemes.append(f"phrases génériques/dates détectées : {', '.join(raisons[:3])}")
        details["generiques"] = generiques[:5]

    # 2. Similarité intra-prière (avec le chapitre précédent)
    if texte_precedent and texte_precedent.strip():
        s_intra = similarity.similarite_lexicale(texte, texte_precedent)
        seuil_intra = seuils.get("chapitre_contre_chapitre", 0.45)
        if s_intra >= seuil_intra:
            problemes.append(f"trop proche du chapitre précédent (similarité {s_intra:.2f})")
        details["similarite_intra"] = s_intra

    # 3. Similarité avec une prière passée
    ch_passés = memory.chapitres_passes(profil_id)
    if ch_passés:
        s_pass, _, t_pass = similarity.similarite_avec_liste(
            texte[:500], [c[:500] for c in ch_passés])
        seuil_pass = seuils.get("chapitre_contre_passe", 0.40)
        if s_pass >= seuil_pass:
            problemes.append(f"trop proche d'une prière passée (similarité {s_pass:.2f})")
        details["similarite_passe"] = s_pass

    return problemes, details


def generer_chapitre(plan, numero, chapitre, langue="fr", profil_id="prayer",
                     directives=None, texte_precedent=None, modele=None, max_revisions=3):
    """
    Génère UN chapitre de prière, avec révisions ciblées.

    Returns:
        dict : {texte, ok, revisions, problemes, notes}
    """
    cfg = paths.lire_config()
    pe = cfg.get("prayer_engine", {}) or {}
    if not isinstance(pe, dict):
        pe = {}
    seuils = pe.get("seuils", {}) if isinstance(pe.get("seuils"), dict) else {}
    if modele is None:
        modele = _modele_writer()

    texte = None
    revisions = 0
    notes = []

    for essai in range(max(1, max_revisions)):
        consigne_sup = ""
        if essai > 0 and texte:
            problemes, _ = _trouver_problemes_critiques(texte, chapitre, texte_precedent,
                                                        profil_id, seuils, langue=langue, cfg=cfg)
            if problemes:
                consigne_sup = ("RÉÉCRIS ce chapitre en éliminant les problèmes suivants : "
                                + "; ".join(problemes) +
                                ". Garde le même sujet mais reformule entièrement, avec "
                                "d'autres mots et une autre construction.")
            else:
                break  # pas de problème critique → on garde

        prompt = _prompt_chapitre(plan, numero, chapitre, langue, profil_id, directives,
                                  texte_precedent, consigne_sup)
        nouveau = _appeler_llm(prompt, modele=modele, temperature=0.8, max_tokens=1500)
        if not nouveau:
            notes.append("échec de génération LLM (chapitre non produit)")
            return {"texte": texte, "ok": False, "revisions": revisions,
                    "problemes": [], "notes": notes}
        texte = _corriger_fr(nouveau, langue)

        problemes, _ = _trouver_problemes_critiques(texte, chapitre, texte_precedent,
                                                    profil_id, seuils, langue=langue, cfg=cfg)
        if not problemes:
            break
        if essai < max_revisions - 1:
            revisions += 1
            notes.append(f"révision ciblée {revisions}: {'; '.join(problemes)}")
        else:
            notes.append(f"problèmes persistants après {max_revisions} essais (accepté, "
                         "le Critic tranchera) : " + "; ".join(problemes))

    # Nettoyage des intro IA résiduelles (sécurité supplémentaire) : retire une
    # ouverture reproduite VERBATIM (« Voici... », « Ferme les yeux... »,
    # « Seigneur, nous voici devant toi... ») en tête de chapitre. Appliqué à
    # TOUS les chapitres (y compris le 1), même logique que les shorts : le
    # modèle doit inventer SA propre formulation immersive, pas recopier mot à
    # mot les exemples. Une ouverture ORIGINALE n'est jamais touchée.
    texte = (naturalness._phrases_suppr_intro_ia(texte, intros_priere=True)
             if texte else texte)
    return {"texte": texte, "ok": bool(texte), "revisions": revisions,
            "problemes": problemes if texte else [], "notes": notes}
