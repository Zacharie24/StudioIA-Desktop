import json, sys, os, requests, logging
from pathlib import Path
import time
import re

try:
    from core import paths
except ImportError:
    _rac = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.insert(0, _rac)
    from core import paths

from modules.content.natural_style import natural_style

# Import des modules web research et IA online
sys.path.insert(0, str(paths.MODULES_DIR / "brain"))
from web_research import enrichir_prompt_avec_recherche, est_connecte_internet
from ia_online import generer_prompt_online
from spelling_corrector import corriger_chapitre, verifier_chapitre

# Content Intent Guard - detection & rewrite for meta/AI references
try:
    from modules.brain.content_guard import verifier_texte, reecrire_si_necessaire, valider_priere_llm, log_guard
except ImportError:
    # Fallback si module pas encore dispo
    def verifier_texte(texte, langue, config):
        return {"ok": True, "purete": 100, "violations": [], "categories": []}
    def reecrire_si_necessaire(texte, langue, config, max_essais=2):
        return texte
    def valider_priere_llm(texte, langue):
        return {"purete": 100, "verdict": "ACCEPTED", "raisons": []}
    def log_guard(statut, categorie, confiance, raison, action):
        pass
    # Fallback si module pas encore dispo
    def verifier_texte(texte, langue, config):
        return {"ok": True, "purete": 100, "violations": [], "categories": []}
    def reecrire_si_necessaire(texte, langue, config, max_essais=2):
        return texte
    def valider_priere_llm(texte, langue):
        return {"purete": 100, "verdict": "ACCEPTED", "raisons": []}
    def log_guard(statut, categorie, confiance, raison, action):
        pass

# Style pasteur : intros immersives, repetitions guidees, outros de benediction
from style_pasteur import bloc_style_pasteur_long

# Import du système de profils
from core.profiles.profile_manager import get_manager as get_profile_manager
from core.profiles.content_profiles import (
    normalize_content_type,
    resolve_content_profile,
    stamp_project_profile,
)

# Import script_review pour export checkpoint
sys.path.insert(0, str(Path(__file__).parent))
try:
    from script_review import exporter_chapitres_pour_revue
except ImportError:
    def exporter_chapitres_pour_revue(projet_path):
        pass

# Import LanguageEngine (Phase 2)
try:
    from language_engine import (
        LanguageEngine, LanguageMode, LanguageStyle, SupportedLanguage,
        FrenchProcessor, EnglishProcessor, HaitianCreoleProcessor
    )
    LANGUAGE_ENGINE_AVAILABLE = True
except ImportError:
    LANGUAGE_ENGINE_AVAILABLE = False
    # Fallback enums
    from enum import Enum
    class LanguageMode(str, Enum):
        GENERATE_NATIVE = "generate_native"
        TRANSLATE_ADAPT = "translate_adapt"
        USE_AS_IS = "use_as_is"
    class LanguageStyle(str, Enum):
        NARRATION_ORAL = "narration_orale"
        ECRIT = "ecrit"
        FORMAL = "formel"
        CONVERSATIONNEL = "conversationnel"
    class SupportedLanguage(str, Enum):
        FRENCH = "fr"
        ENGLISH = "en"
        HAITIAN_CREOLE = "ht"

# Import SmartRevision (Phase 2)
try:
    from smart_revision import SmartRevision, quick_revise
    SMART_REVISION_AVAILABLE = True
except ImportError:
    SMART_REVISION_AVAILABLE = False
    def quick_revise(text: str, language: str = "ht", threshold: int = 75):
        return text, None

# Import CreoleQualityChecker (Phase 2)
try:
    from creole_quality import CreoleQualityChecker
    CREOLE_QUALITY_AVAILABLE = True
except ImportError:
    CREOLE_QUALITY_AVAILABLE = False

# Import unified config for LanguageEngineConfig
try:
    from modules.config.unified_config import get_config
    UNIFIED_CONFIG_AVAILABLE = True
except ImportError:
    UNIFIED_CONFIG_AVAILABLE = False

def _apply_language_engine(text: str, language: str, content_type: str, job_id: str = None) -> str:
    """
    Apply LanguageEngine post-processing to generated text.

    This includes:
    - Language-specific naturalization (French/English/Creole)
    - Quality checks (CreoleQualityChecker for Haitian Creole)
    - Smart revision based on user preferences
    - Content guard validation (already done separately for prayers)

    Args:
        text: The generated text to process
        language: Language code ("fr", "en", "ht")
        content_type: Type of content ("priere", "storytelling", "general")
        job_id: Optional job ID for structured logging

    Returns:
        Processed text with linguistic improvements applied
    """
    if not LANGUAGE_ENGINE_AVAILABLE:
        return text

    try:
        # Get language engine config
        if UNIFIED_CONFIG_AVAILABLE:
            cfg = get_config()
            lang_cfg = cfg.language_engine

            # Map language code to SupportedLanguage enum
            lang_map = {
                "fr": SupportedLanguage.FRENCH,
                "en": SupportedLanguage.ENGLISH,
                "ht": SupportedLanguage.HAITIAN_CREOLE,
            }
            target_lang = lang_map.get(language, SupportedLanguage.FRENCH)

            # Initialize LanguageEngine with configured mode/style
            engine = LanguageEngine()

            # Process through the appropriate language processor
            # This applies grammar, vocabulary, and style rules
            processed = engine.process_text(
                text=text,
                language=target_lang,
                mode=lang_cfg.default_mode,
                style=lang_cfg.default_style,
            )

            # For Haitian Creole, run quality check and smart revision
            if language == "ht" and CREOLE_QUALITY_AVAILABLE and SMART_REVISION_AVAILABLE:
                checker = CreoleQualityChecker()
                report = checker.check(processed)

                # If quality below threshold, propose revision
                if report.overall_score < lang_cfg.creole_quality_threshold:
                    log(f"  Creole quality below threshold ({report.overall_score}/{lang_cfg.creole_quality_threshold}), applying smart revision", job_id)

                    # Use SmartRevision to improve
                    revision_engine = SmartRevision()
                    proposal = revision_engine.propose_revision(
                        original=processed,
                        language="ht",
                        context=content_type,
                        quality_report=report
                    )

                    # Auto-accept if improvement is significant
                    new_report = checker.check(proposal.proposed_text)
                    if new_report.overall_score > report.overall_score + 10:
                        log(f"  Smart revision applied: score {report.overall_score} -> {new_report.overall_score}", job_id)
                        processed = proposal.proposed_text
                    else:
                        log(f"  Smart revision proposed but not auto-accepted (improvement < 10 pts)", job_id)

            # For all languages, apply naturalization for NARRATION_ORAL style
            if lang_cfg.default_style == LanguageStyle.NARRATION_ORAL:
                processed = engine.naturalize_for_tts(processed, target_lang)

            log(f"  LanguageEngine processing complete for {language}", job_id)
            return processed

    except Exception as e:
        log_error(f"LanguageEngine processing failed (non-blocking): {e}", job_id=job_id)
        # Non-blocking - return original text on failure
        return text

    return text

# Configuration du logging
logging.basicConfig(
    level=logging.INFO,
    format='[%(name)s] %(asctime)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger("BRAIN")

def log(msg, job_id: str = None):
    """Log un message d'info avec préfixe job_id pour traçabilité structurée."""
    if job_id:
        logger.info(f"[JOB:{job_id}] {msg}")
    else:
        logger.info(msg)

def log_error(msg, exc_info=False, job_id: str = None):
    """Log une erreur avec traceback optionnel"""
    if job_id:
        logger.error(f"[JOB:{job_id}] {msg}", exc_info=exc_info)
    else:
        logger.error(msg, exc_info=exc_info)


def _review_chapter_before_tts(text, content_type, language, subject,
                               previous_text="", job_id=None, chapter_title=""):
    """Applies hard editorial checks to fresh and resumed text before TTS."""
    try:
        from modules.content.intent_guard import (
            audit_content, rewrite_if_needed, remove_repeated_chapter_lines,
        )
        cleanup_codes = {"REPEATED_CHAPTER_LINE", "CHAPTER_TITLE_LEAK"}
        text = corriger_chapitre(text)
        issues = audit_content(
            text, content_type, language, previous_text=previous_text,
            chapter_title=chapter_title,
        )
        if any(issue.code in cleanup_codes for issue in issues):
            text, removed = remove_repeated_chapter_lines(
                text, previous_text, chapter_title=chapter_title,
            )
            if removed:
                log(f"Relecture éditoriale stricte : {len(removed)} répétition(s) ou titre(s) retiré(s).", job_id)
            issues = audit_content(
                text, content_type, language, previous_text=previous_text,
                chapter_title=chapter_title,
            )
        if not issues:
            return text

        reviewed = rewrite_if_needed(
            text, content_type, language, subject, max_attempts=1,
            previous_text=previous_text, chapter_title=chapter_title,
        )
        reviewed["text"] = corriger_chapitre(reviewed["text"])
        if any(issue.code in cleanup_codes for issue in reviewed["issues"]):
            cleaned, removed = remove_repeated_chapter_lines(
                reviewed["text"], previous_text, chapter_title=chapter_title,
            )
            if removed:
                reviewed["text"] = cleaned
                log(f"Relecture éditoriale stricte : {len(removed)} répétition(s) ou titre(s) retiré(s) après réécriture.", job_id)
        reviewed["issues"] = audit_content(
            reviewed["text"], content_type, language, previous_text=previous_text,
            chapter_title=chapter_title,
        )
        remaining = reviewed["issues"]
        if remaining:
            codes = ", ".join(sorted({issue.code for issue in remaining}))
            raise ValueError(
                f"Problème éditorial encore présent après correction ({codes}); chapitre bloqué avant TTS."
            )
        log("Relecture éditoriale : consigne retirée ou répétition corrigée avant TTS.", job_id)
        return reviewed["text"]
    except ImportError:
        # Le contrat de prompt reste actif si l'ancien module de contrôle est absent.
        return text


def _complete_chapter_length(text, target_words, subject, title, content_type,
                             language, provider="local", job_id=None):
    """Expand a short chapter in the same language/provider before TTS.

    Automation budgets a small safety margin above the spoken-duration target;
    this bounded completion prevents a model's short answer from silently
    turning a 30-minute request into a 23-minute video.
    """
    body = str(text or "").strip()
    minimum = max(80, int(int(target_words or 0) * 0.95))
    for attempt in range(2):
        current = len(body.split())
        if current >= minimum:
            break
        missing = minimum - current
        if str(language or "fr").lower().startswith("en"):
            prompt = (
                f"Continue the existing {content_type} narration about {subject!r}, in the section {title!r}. "
                f"Add at least {missing} useful words, continuing naturally from its ending. Do not repeat ideas, "
                "restart the introduction, add headings, mention production, or conclude the whole video unless "
                "this is its final section. Return only the continuation.\n\n"
                f"Existing ending: {body[-1100:]}"
            )
        elif str(language or "fr").lower().startswith("ht"):
            prompt = (
                f"Kontinye narasyon an sou {subject!r}, nan pati {title!r}. "
                f"Ajoute omwen {missing} mo itil, kontinye natirèlman apati fen tèks la. Pa repete lide, "
                "pa rekòmanse entwodiksyon an, pa mete tit, pa pale de pwodiksyon, epi pa fini tout videyo a "
                "sof si se dènye pati a. Retounen sèlman kontinyasyon an.\n\n"
                f"Dènye pasaj la: {body[-1100:]}"
            )
        else:
            prompt = (
                f"Continue cette narration {content_type} sur {subject!r}, dans la partie {title!r}. "
                f"Ajoute au moins {missing} mots utiles en reprenant naturellement à la fin. Ne répète pas les idées, "
                "ne recommence pas l'introduction, n'ajoute pas de titre, ne parle pas de la production et ne conclus "
                "pas toute la vidéo sauf s'il s'agit de sa dernière partie. Réponds uniquement avec la suite.\n\n"
                f"Fin actuelle : {body[-1100:]}"
            )
        try:
            if provider == "huggingface":
                continuation, error = appeler_ia_online(
                    prompt, modele="mistral", provider="huggingface", query_recherche=None,
                    max_tokens=min(4096, max(512, int(missing * 2.5 + 200))), temperature=0.65,
                )
                if not continuation:
                    log(f"Complément de longueur indisponible pour {title} : {error}", job_id)
                    break
            else:
                continuation, _ = appeler_ollama(
                    prompt, modele="mistral", temperature=0.65,
                    max_tokens=min(4096, max(512, int(missing * 2.5 + 200))),
                )
            continuation = str(continuation or "").strip()
            if not continuation:
                break
            body = f"{body}\n\n{continuation}".strip()
        except Exception as exc:
            log(f"Complément de longueur échoué pour {title} : {exc}", job_id)
            break
    if len(body.split()) < minimum:
        log(f"Attention : {title} reste sous le budget de durée ({len(body.split())}/{minimum} mots).", job_id)
    return body

def lire_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)

def ecrire_json(path, data):
    from modules.automation.job_state import atomic_write_json
    atomic_write_json(path, data)

def charger_regles_redaction(type_contenu="general", profil_id=None):
    """
    Charge les règles du profil propre au projet/type de contenu.

    Le profil actif global est conservé uniquement comme compatibilité pour
    les appels historiques sans type. Il ne peut plus injecter les règles de
    prière dans un storytelling, un documentaire ou un contenu factuel.

    Returns:
        tuple: (mots_eviter, regles_gen, regles_specifiques_str, profil_data)
    """
    try:
        type_normalise = normalize_content_type(type_contenu)
        profil_resolu = resolve_content_profile(type_normalise, profil_id)
        profil = get_profile_manager().charger(profil_resolu)
        if not profil:
            profil = get_profile_manager().charger("default")
        if not profil:
            return "", "", "", "", {}, {}, None

        rules = profil.get("rules", {})
        manifest = profil.get("manifest", {})

        mots_eviter = ", ".join(rules.get("mots_a_eviter", [])[:10])
        regles_gen  = "\n".join([f"- {r}" for r in rules.get("regles_generales", [])])

        # Règles spécifiques au type de contenu (regles_priere, etc.)
        regles_specifiques = []
        for cle in manifest.get("regles_incluses", []):
            if cle not in ("regles_generales", "mots_a_eviter", "regles_grammaire",
                           "mots_de_remplacement", "phrases_interdites_patterns"):
                valeurs = rules.get(cle, [])
                if isinstance(valeurs, list):
                    regles_specifiques.extend(valeurs)
                elif isinstance(valeurs, dict):
                    for k, v in valeurs.items():
                        regles_specifiques.append(f"{k}: {v}")

        regles_specifiques_str = "\n".join([f"- {r}" for r in regles_specifiques])

        # Règles de grammaire
        regles_grammaire = rules.get("regles_grammaire", [])
        regles_grammaire_str = "\n".join([f"- {r}" for r in regles_grammaire])

        # Remplacements de mots
        mots_remplacement = rules.get("mots_de_remplacement", {})

        # Structure du script
        structure = rules.get("structure_script", {})

        return (mots_eviter, regles_gen, regles_specifiques_str, regles_grammaire_str,
                mots_remplacement, structure, profil)
    except Exception as e:
        log_error(f"Erreur chargement regles profil: {e}")
        return "", "", "", "", {}, {}, None

def construire_consignes_directives(directives):
    """
    Transforme le champ 'directives' d'un projet en consignes claires
    a ajouter au prompt de chaque chapitre.

    Le champ peut etre :
      - un texte libre (str) : tout ce que l'utilisateur veut dire
      - un dict : {"texte": "...", "citer": [...], "interdire": [...],
                   "citer_commentateurs": [...]}

    Returns:
        str: consignes formatees ("" si aucune directive)
    """
    if not directives:
        return ""

    if isinstance(directives, str):
        return f"""
DIRECTIVES DE L'UTILISATEUR (a respecter ABSOLUMENT dans ce chapitre) :
{directives.strip()}
"""

    if not isinstance(directives, dict):
        return ""

    bloc = ["DIRECTIVES DE L'UTILISATEUR (a respecter ABSOLUMENT dans ce chapitre) :"]

    texte = (directives.get("texte") or "").strip()
    if texte:
        bloc.append(texte)

    citer = directives.get("citer")
    if isinstance(citer, list) and citer:
        bloc.append("Ce que l'utilisateur veut CITER / integrer dans le contenu :")
        for c in citer:
            if str(c).strip():
                bloc.append(f"- {str(c).strip()}")
    elif isinstance(citer, str) and citer.strip():
        bloc.append(f"Ce que l'utilisateur veut CITER / integrer : {citer.strip()}")

    interdire = directives.get("interdire")
    if isinstance(interdire, list) and interdire:
        bloc.append("Ce qui est INTERDIT (ne jamais l'ecrire, ne jamais le mentionner) :")
        for c in interdire:
            if str(c).strip():
                bloc.append(f"- {str(c).strip()}")
    elif isinstance(interdire, str) and interdire.strip():
        bloc.append(f"INTERDIT de mentionner : {interdire.strip()}")

    commentateurs = directives.get("citer_commentateurs")
    if isinstance(commentateurs, list) and commentateurs:
        noms = [str(n).strip() for n in commentateurs if str(n).strip()]
        if noms:
            bloc.append(
                "Spectateurs a citer par leur prenom (merci leur et prie pour eux "
                "dans le texte, avec bienveillance et naturel) : "
                + ", ".join(noms))
    elif isinstance(commentateurs, str) and commentateurs.strip():
        bloc.append(f"Spectateurs a citer par leur prenom : {commentateurs.strip()}")

    return "\n".join(bloc) + "\n"


def _get_directives_project(project):
    """Extrait le champ directives d'un project.json (dict ou str)."""
    return project.get("directives")


def get_prompt_chapitre(type_contenu, sujet, numero, total, titre, mots_cible, langue, directives=None, intro_mode="ai_generated"):
    type_contenu = normalize_content_type(type_contenu)
    # L'appel à l'action est ajouté avec une formule validée après tous les
    # garde-fous. On réserve sa place uniquement dans le dernier chapitre.
    if type_contenu == "priere" and numero >= total:
        try:
            from modules.content.prayer_cta import cta_word_count
            mots_cible = max(40, int(mots_cible) - cta_word_count(langue))
        except Exception:
            pass
    mots_eviter, regles_gen, regles_specifiques, regles_grammaire, \
        mots_remplacement, structure, profil = charger_regles_redaction(type_contenu)

    # Construire les consignes spécifiques au profil
    consignes_profil = natural_style(langue, type_contenu)
    if regles_specifiques:
        consignes_profil += f"""
Regles specifiques de ce type de contenu :
{regles_specifiques}"""

    if regles_grammaire:
        consignes_profil += f"""
Regles de grammaire :
{regles_grammaire}"""

    if mots_eviter:
        consignes_profil += f"""
Mots a eviter (ne JAMAIS les utiliser) :
- {mots_eviter}"""

    if regles_gen:
        consignes_profil += f"""
Regles generales :
{regles_gen}"""

    # DIRECTIVES DE L'UTILISATEUR (citer / interdire / commentateurs)
    if directives:
        bloc_directives = construire_consignes_directives(directives)
        if bloc_directives:
            consignes_profil += "\n" + bloc_directives

    # STYLE PASTEUR (prieres uniquement) : posture de pasteur, intro immersive
    # au chapitre 1, repetition guidee en milieu de video, outro de benediction
    # sur le dernier chapitre. Varie par sujet pour que chaque priere soit differente.
    # NOTE: L'intro immersive n'est injectée QUE si intro_mode == "ai_generated"
    # (mode human_selected ou none = pas d'injection d'intro IA)
    if type_contenu == "priere" and intro_mode == "ai_generated":
        bloc_style = bloc_style_pasteur_long(sujet, numero, total, langue)
        if bloc_style:
            consignes_profil += "\n\n" + bloc_style

    # CONSIGNES LINGUISTIQUES STRICTES
    if langue == "fr":
        consigne_langue = """CRITICAL LANGUAGE RULE:
- YOU MUST WRITE EXCLUSIVELY IN FRENCH
- NEVER use English words or phrases
- If you accidentally use English, correct it immediately
- All text must be in French, period.
- ORTHOGRAPHE IRREPROCHABLE : pas de fautes, pas de 's' manquant (ecris 'chasser',
  jamais 'chaser'), tous les accents francais (é è ê à ù ç) bien places.
- NE JAMAIS laisser un mot anglais dans la phrase : 'almighty' -> 'tout-puissant',
  'Lord' -> 'Seigneur', 'God' -> 'Dieu', 'holy spirit' -> 'Saint-Esprit'.
  Reecris chaque phrase entierement en francais, sans melange.
- AUCUNE date, AUCUN jour, AUCUNE annee (ni "en 2026", ni "le 9 août", ni
  "aujourd'hui le..."), AUCUNE mention de "genere automatiquement", "par une IA",
  "profil", "communaute", "abonnes" : la priere doit etre intemporelle."""
    elif langue == "ht":
        consigne_langue = """RÈGLE STRICTE DE LANGUE (KREYÒL AYISYEN) :
- OU DWE EKRI ESKLIZIVMAN AN KREYÒL AYISYEN
- PA JAMÈ itilize mo franse oswa anglè san rezon
- Si ou itilize yon mo franse/anglè pa aksidan, korect li touswit
- Tout tèks dwe an kreyòl, pwen.
- VRE KREYÒL AYISYEN : evite tradiksyon mo pou mo depi franse, evite melanj
  franse/kreyòl twòp fò, evite touni atifisyèl, evite anglè enitil.
- KENBE: akzent, apòstwòf, pontoasyon, non pòp, ekspresyon kreyòl.
- PA JAMÈ ajoute kontni relijye otomatikman si sa pa demande.
- PA gen dat, pa gen jou, pa gen lane (ni "an 2026", ni "9 out", ni "jodi a..."),
  pa gen mansyon "jenere otomatikman", "pa yon IA", "pwofil", "kominote",
  "abonnè" : priyè a dwe san tan."""
    else:
        consigne_langue = """CRITICAL LANGUAGE RULE:
- YOU MUST WRITE EXCLUSIVELY IN ENGLISH
- NEVER use French words or phrases
- If you accidentally use French, correct it immediately
- All text must be in English, period."""

    if type_contenu == "priere":
        if langue == "en":
            return f"""You are a Protestant Christian author writing a heartfelt prayer.
Write chapter {numero} of {total} of a long Christian prayer about: "{sujet}"
Chapter title: {titre}

CRITICAL INSTRUCTION FOR CHAPTER 1:
- Start with a NATURAL, human-like opening addressing God directly - DO NOT say "Here is my suggestion", "I propose", "Let me tell you", "Today I want to talk about"
- Start with a STRONG HOOK: a direct address to God, a biblical truth, or a spiritual reality
- Make the first 3 sentences spiritually meaningful and compelling

CRITICAL INSTRUCTION FOR ALL CHAPTERS:
- NEVER mention "video", "chapter", "script", "generated", "AI", "auto-generated", "content", "this chapter", "in this chapter", "next chapter"
- NO dates, no day, no year (not "in 2026", not "on August 9"), NO mention of "profile", "community", "subscribers", "online", "automatically generated", "I'm sharing a prayer with you", "that's all for today": the prayer must be timeless
- NEVER introduce the chapter ("In this chapter we will...", "This chapter covers...", "Let us now...", "Moving to...")
- Write as ONE CONTINUOUS PRAYER flowing naturally from previous chapter
- DO NOT repeat ideas from previous chapters
- Write directly TO GOD in first person (I/me/my)
- Use "Lord", "Father", "God", "Jesus" naturally
- NO Catholic symbols, NO saints, NO Virgin Mary, NO rosary, NO hail mary
- Protestant prayer style: direct, personal, biblical, intercessory
- Each chapter continues the SAME prayer conversation with God

{consigne_langue}

Rules:
- Write ONLY in English
- Exactly {mots_cible} words
- Natural spoken style, like a real person talking to God
- NO AI-style intros like "Here's my suggestion", "I'll talk about"
- No Catholic symbols, no saints, no Virgin Mary
- NEVER repeat ideas from previous chapters
- No titles, no markdown, continuous text only
{consignes_profil}
Write directly:"""
        else:
            return f"""Tu es un auteur chretien protestant qui ecrit une priere sincere du coeur.
Ecris le chapitre {numero} sur {total} d'une longue priere chretienne sur : "{sujet}"
Titre du chapitre : {titre}

INSTRUCTION CRITIQUE POUR LE CHAPITRE 1:
- Commencer par une ADRESSE DIRECTE A DIEU, naturelle et humaine - NE JAMAIS dire "Voici ma proposition", "Je vais te parler de", "Aujourd'hui je veux te parler de", "Nous allons voir", "On va discuter"
- Commencer par une ACCROCHE SPIRITUELLE FORTE: une adresse a Dieu, une verite biblique, une realite spirituelle
- Faire en sorte que les 3 premieres phrases soient claires, spirituellement significatives et captivantes

INSTRUCTION CRITIQUE POUR TOUS LES CHAPITRES:
- NE JAMAIS mentionner "video", "chapitre", "script", "genere", "IA", "automatique", "contenu", "ce chapitre", "dans ce chapitre", "chapitre suivant", "prochain chapitre"
- AUCUNE date, AUCUN jour ni annee, AUCUNE mention de "profil", "communaute", "abonnes", "en ligne", "genere automatiquement", "je te partage une priere", "c'est tout pour aujourd'hui" : la priere est intemporelle
- NE JAMAIS introduire le chapitre ("Dans ce chapitre nous allons...", "Ce chapitre traite de...", "Passons maintenant a...", "Abordons maintenant...")
- Ecrire comme UNE SEULE PRIERE CONTINUE qui coule naturellement du chapitre precedent
- NE REPETER JAMAIS les idees des chapitres precedents
- Ecrire DIRECTEMENT A DIEU a la premiere personne (je/me/mon)
- Utiliser "Seigneur", "Pere", "Dieu", "Jesus" naturellement
- PAS de symboles catholiques, PAS de saints, PAS de vierge Marie, PAS de chapelet, PAS de "je vous salue Marie"
- Style priere protestante : direct, personnel, biblique, intercessoire
- Chaque chapitre continue la MEME conversation de priere avec Dieu

{consigne_langue}

Regles de redaction :
- Ecris UNIQUEMENT en francais
- Exactement {mots_cible} mots
- Style oral, fluide, parle directement a Dieu
- AUCUNE intro type IA comme "Voici ma proposition", "Je vais te parler de", "Aujourd'hui on va voir", "On va discuter de"
- Pas de symboles catholiques, pas de saints, pas de vierge Marie
- NE REPETE JAMAIS les idees des chapitres precedents
- Pas de titres, pas de markdown, texte continu uniquement
{consignes_profil}
Ecris directement :"""

    elif type_contenu == "storytelling":
        if langue == "en":
            return f"""You are a professional storyteller and narrator.
Write chapter {numero} of {total} of an engaging story about: "{sujet}"
Chapter title: {titre}

CRITICAL INSTRUCTION FOR CHAPTER 1:
- Start with a NATURAL, human-like opening - DO NOT say "Here is my suggestion", "I propose", "Let me tell you", "Today I want to talk about"
- Start with a STRONG HOOK: a surprising question, shocking fact, or compelling anecdote
- Make the first 3 sentences irresistible to keep viewers watching

CRITICAL INSTRUCTION FOR ALL CHAPTERS:
- NEVER mention "video", "chapter", "script", "generated", "AI", "auto-generated", "content", "this chapter", "in this chapter", "next chapter"
- NEVER introduce the chapter ("In this chapter we will...", "This chapter covers...", "Let us now...", "Moving to...")
- Write as ONE CONTINUOUS STORY flowing naturally from previous chapter
- DO NOT repeat scenes or ideas from previous chapters
- Each chapter advances the SAME story naturally
- No titles, no markdown, continuous narrative text only
- Natural spoken narrative style, like a real person telling a story

{consigne_langue}

Rules:
- Write ONLY in English
- Exactly {mots_cible} words
- Natural spoken narrative style
- NO AI-style intros like "Here's my suggestion", "I'll talk about"
- Create characters, emotions, tension, and atmosphere
- Each chapter must advance the story
- NEVER repeat scenes or ideas from previous chapters
- No titles, no markdown, continuous narrative text only
{consignes_profil}
Write directly:"""
        else:
            return f"""Tu es un narrateur professionnel et conteur d'histoires.
Ecris le chapitre {numero} sur {total} d'une histoire captivante sur : "{sujet}"
Titre du chapitre : {titre}

INSTRUCTION CRITIQUE POUR LE CHAPITRE 1:
- Commence par une ACCROCHE NATURELLE et humaine - NE JAMAIS dire "Voici ma proposition", "Je vais te parler de", "Aujourd'hui je veux te parler de", "Nous allons voir"
- Commence directement avec une ACCROCHE FORTE: une question surprenante, un fait choquant, ou une anecdote captivante
- Fais en sorte que les 3 premieres phrases soient irresistibles pour garder les spectateurs attentifs

INSTRUCTION CRITIQUE POUR TOUS LES CHAPITRES:
- NE JAMAIS mentionner "video", "chapitre", "script", "genere", "IA", "automatique", "contenu", "ce chapitre", "dans ce chapitre", "chapitre suivant", "prochain chapitre"
- NE JAMAIS introduire le chapitre ("Dans ce chapitre nous allons...", "Ce chapitre traite de...", "Passons maintenant a...", "Abordons maintenant...")
- Ecrire comme UNE SEULE HISTOIRE CONTINUE qui coule naturellement du chapitre precedent
- NE REPETER JAMAIS des scenes ou des idees des chapitres precedents
- Chaque chapitre fait avancer la MEME histoire naturellement
- Pas de titres, pas de markdown, texte narratif continu uniquement
- Style narratif, immersif, avec des descriptions vivantes

{consigne_langue}

Regles :
- Ecris UNIQUEMENT en francais
- Exactement {mots_cible} mots
- Style narratif, immersif, avec des descriptions vivantes
- Cree des personnages, des emotions, de la tension et de l'atmosphere
- Chaque chapitre doit faire avancer l'histoire
- NE REPETE JAMAIS des scenes ou des idees des chapitres precedents
- AUCUNE intro type IA comme "Voici ma proposition", "Je vais te parler de", "Aujourd'hui on va voir"
- Pas de titres, pas de markdown, texte narratif continu uniquement
{consignes_profil}
Ecris directement :"""

    else:
        # general
        if langue == "en":
            return f"""You are a professional YouTube narrator and content creator.
Write chapter {numero} of {total} of an engaging video script about: "{sujet}"
Chapter title: {titre}

CRITICAL INSTRUCTION FOR CHAPTER 1:
- Start with a NATURAL, human-like opening - DO NOT say "Here is my suggestion", "I propose", "Let me tell you", "Today I want to talk about"
- Start with a STRONG HOOK: a surprising question, shocking statistic, or compelling anecdote
- Make the first 3 sentences irresistible to keep viewers watching

CRITICAL INSTRUCTION FOR ALL CHAPTERS:
- NEVER mention "video", "chapter", "script", "generated", "AI", "auto-generated", "content", "this chapter", "in this chapter", "next chapter"
- NEVER introduce the chapter ("In this chapter we will...", "This chapter covers...", "Let us now...", "Moving to...")
- Write as ONE CONTINUOUS VIDEO flowing naturally from previous chapter
- DO NOT repeat ideas from previous chapters
- Each chapter continues the SAME video naturally
- No titles, no markdown, continuous text only
- Natural spoken style, like a real person talking

{consigne_langue}

Rules:
- Write ONLY in English
- Exactly {mots_cible} words
- Natural spoken style, like a real person talking
- NO AI-style intros like "Here's my suggestion", "I'll talk about", "Today we'll explore"
- NEVER repeat ideas from previous chapters
- No titles, no markdown, continuous text only
{consignes_profil}
Write directly:"""
        else:
            return f"""Tu es un narrateur professionnel pour YouTube.
Ecris le chapitre {numero} sur {total} d'un script video captivant sur : "{sujet}"
Titre du chapitre : {titre}

INSTRUCTION CRITIQUE POUR LE CHAPITRE 1:
- Commence par une ACCROCHE NATURELLE et humaine - NE JAMAIS dire "Voici ma proposition", "Je vais te parler de", "Aujourd'hui je veux te parler de", "Nous allons voir"
- Commence directement avec une ACCROCHE FORTE: une question surprenante, un fait choquant, ou une anecdote captivante
- Fais en sorte que les 3 premieres phrases soient irresistibles pour garder les spectateurs attentifs

INSTRUCTION CRITIQUE POUR TOUS LES CHAPITRES:
- NE JAMAIS mentionner "video", "chapitre", "script", "genere", "IA", "automatique", "contenu", "ce chapitre", "dans ce chapitre", "chapitre suivant", "prochain chapitre"
- NE JAMAIS introduire le chapitre ("Dans ce chapitre nous allons...", "Ce chapitre traite de...", "Passons maintenant a...", "Abordons maintenant...")
- Ecrire comme UNE SEULE VIDEO CONTINUE qui coule naturellement du chapitre precedent
- NE REPETER JAMAIS les idees des chapitres precedents
- Chaque chapitre continue la MEME video naturellement
- Pas de titres, pas de markdown, texte continu uniquement
- Style oral naturel, comme si une personne reellement parlait

{consigne_langue}

Regles :
- Ecris UNIQUEMENT en francais
- Exactement {mots_cible} mots
- Style oral naturel, comme si une personne reellement parlait
- AUCUNE intro type IA comme "Voici ma proposition", "Je vais te parler de", "Aujourd'hui on va voir", "On va discuter de"
- NE REPETE JAMAIS les idees des chapitres precedents
- Pas de titres, pas de markdown, texte continu uniquement
{consignes_profil}
Ecris directement :"""

def get_prompt_plan(type_contenu, sujet, nb_chapitres, langue, directives=None):
    type_contenu = normalize_content_type(type_contenu)
    _, regles_gen, regles_specifiques, _, _, structure, profil = charger_regles_redaction(type_contenu)
    consignes_plan_profil = ""
    if regles_gen or regles_specifiques or structure:
        lignes_structure = "\n".join(f"- {k}: {v}" for k, v in (structure or {}).items())
        nom_profil = profil.get("manifest", {}).get("name", type_contenu) if profil else type_contenu
        consignes_plan_profil = f"""
RÈGLES DU PROFIL {nom_profil} :
{regles_gen}
{regles_specifiques}
{lignes_structure}
"""
    directives_plan = natural_style(langue, type_contenu)
    if directives:
        bloc = construire_consignes_directives(directives)
        if bloc:
            directives_plan += f"""
DIRECTIVES DE L'UTILISATEUR pour le plan (respecte-les) :
{bloc}"""

    if type_contenu == "priere":
        if langue == "en":
            return f"""You are a Protestant Christian author creating a prayer plan.
Create a plan of {nb_chapitres} DIFFERENT chapters for a Christian prayer about: "{sujet}"
Each chapter must cover a UNIQUE aspect: praise, confession, intercession, thanksgiving, petition, etc.
The chapters must flow as ONE CONTINUOUS PRAYER - no introductions per chapter, no "In this chapter..." transitions.
Each chapter continues the same conversation with God naturally from the previous one.
{directives_plan}
Reply ONLY with valid JSON:
{{"chapitres": ["Title 1", "Title 2", "Title 3"]}}"""
        else:
            return f"""Tu es un auteur chretien protestant creant un plan de priere.
Cree un plan de {nb_chapitres} chapitres DIFFERENTS pour une priere chretienne sur : "{sujet}"
Chaque chapitre doit couvrir un aspect UNIQUE : louange, confession, intercession, action de grace, petition, etc.
Les chapitres doivent couler comme UNE SEULE PRIERE CONTINUE - pas d'introduction par chapitre, pas de transitions "Dans ce chapitre...".
Chaque chapitre continue la meme conversation avec Dieu naturellement depuis le precedent.
{directives_plan}
Reponds UNIQUEMENT avec un JSON valide :
{{"chapitres": ["Titre 1", "Titre 2", "Titre 3"]}}"""

    elif type_contenu == "storytelling":
        if langue == "en":
            return f"""You are a professional storyteller creating a story plan.
Create a plan of {nb_chapitres} chapters for an engaging story about: "{sujet}"
The chapters must follow a narrative arc: introduction, rising action, climax, resolution.
Each chapter must be a unique and essential part of the SAME CONTINUOUS STORY.
No chapter introductions, no "In this chapter..." transitions - the story flows naturally.
{directives_plan}
Reply ONLY with valid JSON:
{{"chapitres": ["Chapter title 1", "Chapter title 2", "Chapter title 3"]}}"""
        else:
            return f"""Tu es un narrateur professionnel creant un plan d'histoire.
Cree un plan de {nb_chapitres} chapitres pour une histoire captivante sur : "{sujet}"
Les chapitres doivent suivre un arc narratif : introduction, montee en tension, climax, resolution.
Chaque chapitre doit etre une partie unique et essentielle de la MEME HISTOIRE CONTINUE.
Pas d'introduction par chapitre, pas de transitions "Dans ce chapitre..." - l'histoire coule naturellement.
{directives_plan}
Reponds UNIQUEMENT avec un JSON valide :
{{"chapitres": ["Titre chapitre 1", "Titre chapitre 2", "Titre chapitre 3"]}}"""

    elif type_contenu in ("fun_facts", "educational", "documentary"):
        role_en = {
            "fun_facts": "a rigorous creator of surprising verified facts",
            "educational": "a clear educational writer",
            "documentary": "a rigorous documentary writer",
        }[type_contenu]
        role_fr = {
            "fun_facts": "un créateur rigoureux de faits étonnants et vérifiables",
            "educational": "un auteur pédagogique clair et précis",
            "documentary": "un auteur documentaire rigoureux",
        }[type_contenu]
        if langue == "en":
            return f"""You are {role_en}.
Create a coherent plan of {nb_chapitres} sections about: "{sujet}".
Every section must add new information and remain factually compatible with the subject.
Never invent a statistic, date, source, quotation, witness or expert.
Build one continuous narration with no repeated introduction between sections.
{directives_plan}
{consignes_plan_profil}
Reply ONLY with valid JSON:
{{"chapitres": ["Section title 1", "Section title 2", "Section title 3"]}}"""
        return f"""Tu es {role_fr}.
Crée un plan cohérent de {nb_chapitres} sections sur : "{sujet}".
Chaque section doit apporter une information nouvelle et rester factuellement compatible avec le sujet.
N'invente jamais de statistique, date, source, citation, témoin ou spécialiste.
Construis une narration continue, sans nouvelle introduction entre les sections.
{directives_plan}
{consignes_plan_profil}
Réponds UNIQUEMENT avec un JSON valide :
{{"chapitres": ["Titre section 1", "Titre section 2", "Titre section 3"]}}"""

    else:
        if langue == "en":
            return f"""You are a YouTube content creator creating a video plan.
Create a plan of {nb_chapitres} chapters for an engaging video about: "{sujet}"
Each chapter must cover a different and unique aspect of the topic.
The chapters must flow as ONE CONTINUOUS VIDEO - no introductions per chapter, no "In this chapter..." transitions.
Each chapter continues naturally from the previous one.
{directives_plan}
Reply ONLY with valid JSON:
{{"chapitres": ["Title 1", "Title 2", "Title 3"]}}"""
        else:
            return f"""Tu es un createur de contenu YouTube creant un plan de video.
Cree un plan de {nb_chapitres} chapitres pour une video captivante sur : "{sujet}"
Chaque chapitre doit couvrir un aspect different et unique du sujet.
Les chapitres doivent couler comme UNE SEULE VIDEO CONTINUE - pas d'introduction par chapitre, pas de transitions "Dans ce chapitre...".
Chaque chapitre continue naturellement depuis le precedent.
{directives_plan}
Reponds UNIQUEMENT avec un JSON valide :
{{"chapitres": ["Titre 1", "Titre 2", "Titre 3"]}}"""

def choisir_providers():
    """Hugging Face est la source des textes, sauf choix local explicite."""
    try:
        config = paths.lire_config() or {}
        selected = str(config.get("fournisseur_llm") or "huggingface").strip().lower()
        provider = "local" if selected in {"ollama", "local"} else "huggingface"
        # Le sélecteur visible Configuration est la source de vérité. Ignorer
        # l'ancien dictionnaire providers évite qu'un vieux réglage local
        # remplace silencieusement Hugging Face.
        return {"plan": provider, "chapitre": provider}
    except:
        return {"plan": "huggingface", "chapitre": "huggingface"}


def activer_recherche_web():
    """Vérifie si la recherche web est activée dans config.json"""
    try:
        config = lire_json(str(paths.config_path()))
        return config.get("web_research", False)
    except:
        return False


def appeler_ollama(prompt, modele=None, temperature=0.8, timeout=720, max_tokens=1024):
    """Appel LLM unifié (Ollama local ou OmniRoute cloud)"""
    if modele is None:
        modele = "mistral"
    try:
        from llm import appeler_llm
    except ImportError:
        sys.path.insert(0, str(Path(__file__).parent.parent))
        from llm import appeler_llm
    # Le flux Ollama fournit des battements de vie à l'interface. Sans cela,
    # une génération CPU pouvait sembler figée pendant plusieurs minutes alors
    # qu'elle travaillait (ou, pire, restait bloquée sans signal visible).
    def _progress_llm(info):
        try:
            from modules.automation.progress import get as progress_get, etape as progress_etape
            current = progress_get()
            stage = current.get("etape") or "script"
            message = current.get("message") or "Génération du script avec Ollama..."
            progress_etape(
                stage, message, current.get("pct", -1),
                detail=(f"Ollama répond — modèle {info.get('model', modele)}, "
                        f"{info.get('characters', 0)} caractères reçus"),
                sub_status={"stage": stage, "last_activity": "ollama_stream"},
            )
        except Exception:
            pass

    texte = appeler_llm(prompt, modele=modele, temperature=temperature,
                        max_tokens=max_tokens, timeout=timeout, on_progress=_progress_llm)
    return texte, modele


def appeler_ia_online(prompt, modele="mistral", provider="huggingface", query_recherche=None,
                      max_tokens=2048, temperature=0.7):
    """
    Appel IA en ligne (Hugging Face) avec option de recherche web

    Args:
        prompt: Le prompt à générer
        modele: Le modèle à utiliser
        provider: Le provider (huggingface ou autre)
        query_recherche: Query pour la recherche web (optionnelle)

    Returns:
        (texte, erreur) ou (None, erreur) en cas d'échec
    """
    # Enrichir le prompt avec la recherche web si activé
    if query_recherche:
        prompt_enrichi, internet_disponible = enrichir_prompt_avec_recherche(prompt, query_recherche)
        if internet_disponible:
            log(f"Recherche web effectuée pour: {query_recherche}")
            prompt = prompt_enrichi

    # Si pas d'internet pour la recherche, on continue quand même avec le prompt original
    # car l'IA en ligne peut quand même générer du texte

    texte, internet, erreur = generer_prompt_online(
        prompt, model=modele, provider=provider,
        max_tokens=max_tokens, temperature=temperature,
    )
    if internet and texte:
        return texte, None
    return None, erreur


def synthetiser_avec_ollama(contexte_web, type_synthese="plan"):
    """
    Synthétise le contexte web avec Ollama pour obtenir un résumé factuel.
    C'est une étape intermédiaire avant la génération.
    """
    if type_synthese == "plan":
        prompt_synthese = f"""Tu es un expert en recherche et synthèse d'informations.

Voici des informations issues de Wikipedia sur le sujet:

{contexte_web}

TA TÂCHE:
Crée un plan détaillé de 5 à 25 chapitres (selon la longueur souhaitée) pour une vidéo YouTube ou une prière chrétienne.
Le plan doit être en JSON avec une clé "chapitres" contenant une liste de titres.

Rules:
- Utilise UNIQUEMENT les faits mentionnés dans le contexte ci-dessus
- Ne t'invente pas de détails
- Chaque chapitre doit couvrir un aspect différent du sujet
- Le plan doit suivre une logique narrative ou théologique (selon le type)

Réponds UNIQUEMENT avec du JSON valide:
{{
    "synthese": "Résumé factuel en 3-4 phrases des points clés",
    "chapitres": ["Titre chapitre 1", "Titre chapitre 2", ...]
}}"""
    else:
        prompt_synthese = f"""Tu es un expert en recherche et synthèse d'informations.

Voici des informations issues de Wikipedia:

{contexte_web}

TA TÂCHE:
Crée un résumé factuel et synthétique de ces informations.
Utilise les faits mentionnés, sans ajouter d'interprétation.

Réponds UNIQUEMENT avec du JSON valide:
{{
    "synthese": "Résumé factuel complet en 10-15 phrases"
}}"""

    try:
        synthese_texte, _ = appeler_ollama(prompt_synthese, modele="qwen2.5:7b", temperature=0.3)
        debut = synthese_texte.find("{")
        fin = synthese_texte.rfind("}") + 1
        return json.loads(synthese_texte[debut:fin])
    except Exception as e:
        log_error(f"Erreur synthèse Ollama: {e}")
        return None


def generer_plan_online(sujet, nb_chapitres, type_contenu, langue, directives=None,
                        duree_minutes=30, intro_mode="ai_generated"):
    """
    Génération COMPLETE en mode ONLINE (hybride):
    1. Recherche web (Wikipedia) - détaillée
    2. Synthèse locale avec Ollama (résumer les faits)
    3. Génération locale avec Ollama (plan + chapitres)

    PAS DE HUGGING FACE DANS CE MODE.
    """
    from web_research import chercher_wikipedia_detaille

    log(f"MODE ONLINE (hybride): Recherche détaillée + Synthèse Ollama + Génération Ollama")

    # 1. Recherche web détaillée sur le sujet
    if type_contenu == "priere":
        query_wiki = f"prière chrétienne {sujet} bible théologie"
    else:
        query_wiki = sujet

    wiki_results = chercher_wikipedia_detaille(query_wiki, langue, max_pages=3)

    if not wiki_results:
        log("Aucun résultat Wikipedia détaillé trouvé, continuation sans recherche web...")
        contexte_web = None
    else:
        contexte_web = ""
        for r in wiki_results:
            contexte_web += f"=== {r['title']} ===\n"
            contexte_web += f"Résumé: {r['snippet']}\n"
            if r.get("content"):
                contexte_web += f"Contenu: {r['content'][:2000]}\n"
            contexte_web += "\n"
        log(f"Wikipedia détaillé: {len(wiki_results)} articles avec contenu complet")

    # 2. Synthèse locale avec Ollama
    log("Synthèse des informations avec Ollama...")
    synthese = synthetiser_avec_ollama(contexte_web or "", type_synthese="plan")

    if synthese and "chapitres" in synthese:
        titres = synthese["chapitres"]
        # Limiter au nombre demandé
        if len(titres) > nb_chapitres:
            titres = titres[:nb_chapitres]
        log(f"Plan synthétisé: {len(titres)} chapitres")
    else:
        log_error("Echec synthèse, fallback sur génération directe...")
        # Fallback: génération directe sans synthèse
        prompt_plan = get_prompt_plan(type_contenu, sujet, nb_chapitres, langue, directives)
        if contexte_web:
            prompt_plan = f"""{contexte_web}
[TA TÂCHE]
{prompt_plan}

[INSTRUCTIONS]
Utilise les informations ci-dessus pour créer un plan adapté."""

        plan_texte, _ = appeler_ollama(prompt_plan, modele="qwen2.5:7b", temperature=0.7)
        debut = plan_texte.find("{")
        fin = plan_texte.rfind("}") + 1
        try:
            plan = json.loads(plan_texte[debut:fin])
            titres = plan.get("chapitres", [])
        except:
            log_error("Echec parsing JSON, génération impossible")
            return None, "plan"

    # 3. Génération des chapitres avec Ollama
    mots_par_ch = calculer_mots_par_chapitre(duree_minutes, len(titres))
    chapitres = []

    log(f"Generation de {len(titres)} chapitres avec Ollama...")

    previous_chapter_text = ""
    for i, titre in enumerate(titres, 1):
        prompt_chapitre = get_prompt_chapitre(
            type_contenu, sujet, i, len(titres), titre, mots_par_ch, langue, directives, intro_mode
        )
        prompt_chapitre += _continuity_context(previous_chapter_text, langue)

        # Ajouter le contexte web enrichi si disponible - MIEUX INTÉGRÉ pour prières
        if synthese and "synthese" in synthese:
            if type_contenu == "priere":
                contexte_synthese = f"""[INFORMATIONS BIBLIQUES ET THÉOLOGIQUES VÉRIFIÉES (Wikipedia)]

{synthese["synthese"]}

[POINTS CLÉS À INTÉGRER NATURELLEMENT DANS TA PRIÈRE]

Voici des faits vérifiés à tisser naturellement dans ta prière personnelle:
- Contexte biblique et théologique fourni par la synthèse ci-dessus
- Informations issues de sources fiables

INSTRUCTION: Tu es l'AUTEUR de cette prière. Tu t'adresses à Dieu directement.
Utilise ces faits comme INSPIRATION pour nourrir ta prière, PAS comme une leçon.
Ne CITE PAS Wikipedia. Ne dis PAS "Selon Wikipedia..." ou "Les faits montrent..."
Intègre la vérité biblique comme quelque chose que TU CONNAIS et VIS dans ta relation avec Dieu."""
            else:
                contexte_synthese = f"""[SYNTHÈSE FACTUELLE DES INFORMATIONS]

{synthese["synthese"]}

[POINTS CLÉS À UTILISER]

Voici les faits vérifiés à intégrer dans ton chapitre:
- Contexte factuel fourni par la synthèse ci-dessus
- Informations issues de Wikipedia"""

            prompt_chapitre = f"""{contexte_synthese}

{prompt_chapitre}

[INSTRUCTIONS SUPPLÉMENTAIRES]
- Utilise les faits vérifiés ci-dessus pour enrichir ton contenu
- Ne t'invente pas de détails non mentionnés
- Forme ton raisonnement à partir de ces faits
- Sois l'AUTEUR qui parle depuis son cœur/connaissance, pas un rapporteur"""

        log(f"Generation chapitre {i}/{len(titres)}: {titre}")
        texte_chapitre, _ = appeler_ollama(prompt_chapitre, modele="mistral", temperature=0.8,
                                         max_tokens=min(4096, max(768, int(mots_par_ch * 2.2 + 256))))

        if not texte_chapitre:
            log_error(f"Erreur chapitre {i}")
            return None, f"chapitre_{i}"

        chapitres.append({
            "id": f"ch{i:02d}",
            "titre": titre,
            "texte": texte_chapitre,
            "nb_mots": len(texte_chapitre.split())
        })
        previous_chapter_text = texte_chapitre
        log(f"Chapitre {i} OK ({len(texte_chapitre.split())} mots)")

    # 4. Assemblage final
    return {
        "chapitres": chapitres,
        "titres": titres
    }, None


def _plan_secours(sujet, nb_chapitres, type_contenu):
    """Plan déterministe lorsque le LLM ne produit pas un JSON exploitable.

    Un modèle local peut très bien écrire un bon texte tout en oubliant une
    virgule dans sa réponse structurée. Cette erreur de transport ne doit pas
    empêcher tout le projet de démarrer ni laisser l'utilisateur avec une
    JSONDecodeError sans solution de reprise.
    """
    sujet_propre = (sujet or "ce sujet").strip().rstrip(".")
    if type_contenu == "priere":
        propositions = [
            f"Entrer dans la présence de Dieu — {sujet_propre}",
            "Déposer ce qui pèse sur le cœur",
            "Demander la force, la protection et la paix",
            "Confier ses proches et sa maison à Dieu",
            "Recevoir la consolation et l'espérance",
            "Marcher dans la confiance jour après jour",
            "Conclusion dans la paix et l'abandon à Dieu",
        ]
    elif type_contenu == "fun_facts":
        propositions = [
            f"Le fait le plus surprenant — {sujet_propre}",
            "Ce qui explique ce phénomène",
            "Une comparaison concrète pour le comprendre",
            "Les limites et idées reçues",
            "Le détail final à retenir",
        ]
    elif type_contenu == "educational":
        propositions = [
            f"La question essentielle — {sujet_propre}",
            "Les notions indispensables",
            "Le mécanisme expliqué simplement",
            "Un exemple concret",
            "Synthèse et points à retenir",
        ]
    elif type_contenu == "documentary":
        propositions = [
            f"Ouverture documentaire — {sujet_propre}",
            "Le contexte et les protagonistes",
            "Les événements déterminants",
            "Causes, conséquences et interprétations",
            "Conclusion factuelle",
        ]

    else:
        propositions = [
            f"Introduction — {sujet_propre}",
            "Le contexte et ce qui est en jeu",
            "Les idées essentielles à retenir",
            "Une mise en pratique concrète",
            "Conclusion et ouverture",
        ]
    total = max(1, int(nb_chapitres or 1))
    titres = propositions[:total]
    while len(titres) < total:
        titres.append(f"Approfondissement {len(titres) + 1} — {sujet_propre}")
    return {"chapitres": titres}


def _lire_plan_llm(texte):
    """Extrait et valide le seul schéma accepté pour un plan de chapitres."""
    if not isinstance(texte, str):
        raise ValueError("Réponse LLM absente")
    debut = texte.find("{")
    fin = texte.rfind("}") + 1
    if debut < 0 or fin <= debut:
        raise ValueError("Objet JSON absent de la réponse LLM")
    plan = json.loads(texte[debut:fin])
    titres = plan.get("chapitres") if isinstance(plan, dict) else None
    if not isinstance(titres, list) or not titres:
        raise ValueError("Le plan ne contient aucun chapitre")
    titres = [str(t).strip() for t in titres if str(t).strip()]
    if not titres:
        raise ValueError("Les titres du plan sont vides")
    return {"chapitres": titres}


def generer_plan(sujet, nb_chapitres, type_contenu, langue, directives=None):
    prompt = get_prompt_plan(type_contenu, sujet, nb_chapitres, langue, directives)
    providers = choisir_providers()
    provider = providers.get("plan", "local")
    use_web_search = activer_recherche_web()

    log(f"Provider plan: {provider}")
    log(f"Recherche web: {'activée' if use_web_search else 'désactivée'}")

    if provider == "huggingface":
        # Utiliser le sujet comme query pour la recherche web si activé
        query = sujet if use_web_search else None
        texte, erreur = appeler_ia_online(prompt, modele="mistral", provider="huggingface", query_recherche=query)
        if texte:
            return _lire_plan_llm(texte)
        else:
            log_error(f"Erreur Hugging Face: {erreur}", exc_info=True)
            raise RuntimeError(
                f"Génération du plan Hugging Face indisponible : {erreur}. "
                "Aucun texte local n'a été généré. Choisis manuellement le mode local "
                "dans Configuration si tu souhaites l'utiliser."
            )
    else:
        # Un SEUL modele pour tout le pipeline (plan + chapitres = mistral) :
        # charger qwen2.5 ET mistral en meme temps sature la RAM (16 Go sur ce PC)
        # et fige Ollama (thrashing). mistral suffit pour le plan JSON (deja utilise
        # par les shorts).
        texte, _ = appeler_ollama(prompt, modele="mistral", temperature=0.7)

    # Le JSON renvoyé par le LLM peut être malformé (virgule manquante, texte
    # parasite). Deux essais au maximum, puis un plan local valide : un défaut
    # de format du modèle ne doit jamais arrêter la génération complète.
    for _tentative in range(2):
        try:
            return _lire_plan_llm(texte)
        except Exception as e:
            if _tentative == 0:
                log(f"Plan JSON malforme ({e}), nouvelle tentative...")
                if provider == "huggingface":
                    texte, erreur = appeler_ia_online(
                        prompt, modele="mistral", provider="huggingface",
                        query_recherche=None, max_tokens=2048, temperature=0.7,
                    )
                    if not texte:
                        raise RuntimeError(
                            f"Hugging Face n'a pas fourni un plan valide après une nouvelle tentative : {erreur}"
                        )
                else:
                    texte, _ = appeler_ollama(prompt, modele="mistral", temperature=0.7)
            else:
                if provider == "huggingface":
                    raise RuntimeError(f"Réponse de plan Hugging Face invalide après deux essais : {e}")
                log_error(f"Plan JSON malforme apres 2 essais ({e}); plan local de secours utilise.")
                return _plan_secours(sujet, nb_chapitres, type_contenu)

def _continuity_context(previous_text, language):
    """Donne au modèle la vraie fin précédente, sans lui faire répéter l'intro."""
    tail = re.sub(r"\s+", " ", str(previous_text or "").strip())[-1400:]
    if not tail:
        return ""
    lang = str(language or "fr").lower()
    if lang.startswith("en"):
        instruction = (
            "Continue directly from the preceding passage. Do not restart the story, "
            "do not repeat an introduction, and do not mention this context."
        )
    elif lang.startswith("ht"):
        instruction = (
            "Kontinye dirèkteman apre pasaj anvan an. Pa rekòmanse istwa a, "
            "pa repete entwodiksyon an, epi pa mansyone kontèks sa a."
        )
    else:
        instruction = (
            "Continue directement après le passage précédent. Ne recommence pas le sujet, "
            "ne répète pas d'introduction et ne mentionne jamais ce contexte."
        )
    return f"\n\n[CONTINUITY CONTEXT — DO NOT REPEAT]\n{tail}\n[INSTRUCTION]\n{instruction}\n"


def _has_language_leak(text, language):
    """Détecte un mélange évident ; la correction reste volontairement prudente."""
    words = set(re.findall(r"[A-Za-zÀ-ÿ']+", str(text or "").lower()))
    lang = str(language or "fr").lower()
    if lang.startswith("en"):
        markers = {"elle", "il", "dans", "avec", "pour", "mais", "une", "des", "les", "est", "pas", "son", "sa", "ses"}
    elif lang.startswith("fr"):
        markers = {"the", "and", "with", "that", "this", "her", "his", "she", "was", "were", "from", "into"}
    else:
        return False
    return len(words.intersection(markers)) >= 4


def _project_channel_name(project):
    snapshot = project.get("channel_snapshot") if isinstance(project, dict) else {}
    return str((project or {}).get("channel_name") or (snapshot or {}).get("name") or "").strip()


def _append_final_cta(texte, project, type_contenu, langue, sujet):
    """Un seul appel à l'action, à la dernière partie seulement."""
    channel_name = _project_channel_name(project)
    if type_contenu == "priere":
        from modules.content.prayer_cta import append_prayer_cta
        return append_prayer_cta(texte, langue, sujet, channel_name)
    from modules.content.engagement_cta import append_final_engagement
    return append_final_engagement(texte, type_contenu, langue, channel_name, seed=sujet)


def generer_chapitre(sujet, numero, total, titre, mots_cible, type_contenu, langue,
                      directives=None, intro_mode="ai_generated", previous_context=""):
    prompt = get_prompt_chapitre(type_contenu, sujet, numero, total, titre, mots_cible, langue, directives, intro_mode)
    prompt += _continuity_context(previous_context, langue)
    providers = choisir_providers()
    provider = providers.get("chapitre", "local")
    use_web_search = activer_recherche_web()

    log(f"Provider chapitre {numero}: {provider}")
    if use_web_search:
        log(f"Recherche web activée pour le chapitre {numero}")

    if provider == "huggingface":
        # Utiliser le sujet comme query pour la recherche web si activé
        query = sujet if use_web_search else None
        max_tokens = min(4096, max(1024, int(mots_cible * 2.4 + 320)))
        texte, erreur = appeler_ia_online(
            prompt, modele="mistral", provider="huggingface", query_recherche=query,
            max_tokens=max_tokens, temperature=0.75,
        )
        if texte:
            # Les longues vidéos ne doivent pas être raccourcies parce qu'un
            # fournisseur s'arrête trop tôt. Une unique réécriture complète
            # conserve le style du chapitre, mais exige le budget de mots.
            minimum = max(80, int(mots_cible * 0.90))
            if len(texte.split()) < minimum or _has_language_leak(texte, langue):
                language_rewrite = _has_language_leak(texte, langue)
                reprise = (
                    f"{prompt}\n\nIMPORTANT: le brouillon précédent était trop court. "
                    f"Réécris le chapitre entier entre {minimum} et {mots_cible + 25} mots. "
                    "Ne donne aucune explication, seulement le texte final."
                )
                if language_rewrite:
                    reprise += " The draft mixed languages. Write exclusively in the requested language; do not keep any foreign-language words."
                texte_long, _ = appeler_ia_online(
                    reprise, modele="mistral", provider="huggingface", query_recherche=None,
                    max_tokens=max_tokens, temperature=0.72,
                )
                if (texte_long and not _has_language_leak(texte_long, langue)
                        and (len(texte_long.split()) >= minimum or len(texte_long.split()) >= len(texte.split()))):
                    texte = texte_long
            return texte
        log_error(f"Erreur Hugging Face: {erreur}", exc_info=True)
        raise RuntimeError(
            f"Génération Hugging Face indisponible : {erreur}. "
            "Aucun texte local n'a été généré. Choisis manuellement le mode local "
            "dans Configuration si tu souhaites l'utiliser."
        )
    else:
        # Mode local: enrichir avec Wikipedia si activé
        if use_web_search:
            from web_research import chercher_wikipedia
            # Pour prières, recherche plus ciblée
            if type_contenu == "priere":
                query_wiki = f"prière chrétienne {titre} bible"
            else:
                query_wiki = titre

            wiki_results = chercher_wikipedia(query_wiki)
            if wiki_results:
                contexte_web = ""
                for r in wiki_results[:2]:
                    contexte_web += f"Titre: {r['title']}\n"
                    contexte_web += f"Snippet: {r['snippet']}\n\n"

                if type_contenu == "priere":
                    contexte_enrichi = f"""[INFORMATIONS BIBLIQUES VÉRIFIÉES POUR CE CHAPITRE]

{contexte_web}

[INSTRUCTION IMPORTANTE]
Tu es l'AUTEUR de cette prière qui s'adresse à Dieu.
Utilise ces faits bibliques comme INSPIRATION personnelle pour nourrir ta prière.
Ne CITE PAS Wikipedia. Ne fais PAS de rapport.
Intègre la vérité comme quelque chose que TU CONNAIS dans ta relation avec Dieu.
Parle depuis TON CŒUR, depuis TA FOI."""

                    prompt = f"""{contexte_enrichi}

{prompt}"""
                else:
                    prompt = f"""[INFORMATIONS FACTUELLES VÉRIFIÉES]

{contexte_web}

{prompt}

[INSTRUCTION]
Utilise ces faits pour enrichir ton contenu naturellement, sans les citer directement."""

        return appeler_ollama(prompt, modele="mistral", temperature=0.8,
                              max_tokens=min(4096, max(768, int(mots_cible * 2.2 + 256))))[0]

def calculer_nb_chapitres(duree_minutes):
    if duree_minutes <= 15:
        return 5
    elif duree_minutes <= 30:
        return 8
    elif duree_minutes <= 60:
        return 15
    elif duree_minutes <= 90:
        return 20
    else:
        return 25

def calculer_mots_par_chapitre(duree_minutes, nb_chapitres, mots_par_minute=130):
    # Automation peut calibrer ce débit à partir des durées réelles observées.
    mots_total = duree_minutes * max(90, min(int(mots_par_minute or 130), 190))
    return int(mots_total // nb_chapitres)

def main():
    project_path = sys.argv[1]
    # job_id can be passed as 2nd argument (optional)
    job_id = sys.argv[2] if len(sys.argv) > 2 else None
    config = lire_json(str(paths.config_path()))
    project_file = os.path.join(project_path, "project.json")
    project = stamp_project_profile(lire_json(project_file))
    # Migration additive : les champs historiques restent présents et les
    # nouveaux champs rendent le choix éditorial explicite pour la reprise.
    ecrire_json(project_file, project)

    # Correction anti-crash : garantir que les sous-dossiers existent avant d'ecrire
    # (le pipeline cree deja chapters/audio/images/export, mais on se protege ici
    # pour les lancements manuels directs via app_gui ou scripts.)
    try:
        os.makedirs(os.path.join(project_path, "chapters"), exist_ok=True)
        os.makedirs(os.path.join(project_path, "audio"), exist_ok=True)
        os.makedirs(os.path.join(project_path, "images"), exist_ok=True)
    except Exception as e:
        log(f"Attention: creation sous-dossiers impossible: {e}", job_id)

    # Hook de progression pour l'interface web (barre de progression /automation)
    try:
        _root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        if _root not in sys.path:
            sys.path.insert(0, _root)
        from modules.automation.progress import etape as _prog_etape
        from modules.automation.progress import terminer_etape as _prog_fin
        from modules.automation.progress import configure_step_weights, DEFAULT_STEP_WEIGHTS
        # Initialiser les poids pour le script (plan + chapitres)
        configure_step_weights({"plan": 30, "chapitres": 70})
    except Exception:
        def _prog_etape(nom, message, pct, detail=""):
            pass
        def _prog_fin(nom, statut="termine", message=""):
            pass

    sujet        = project["sujet"]
    langue       = project.get("langue", "fr")
    type_contenu = normalize_content_type(project.get("type_contenu", "general"))
    directives   = project.get("directives")
    from modules.content.natural_style import channel_references
    references = channel_references(Path(project_path).parent, project.get("youtube_account_id"),
                                    type_contenu, langue, exclude=project_path)
    from modules.content.channel_performance import performance_context
    performance_prompt, evidence = performance_context(
        project.get("youtube_account_id"), "long", langue,
        expected_channel_id=project.get("youtube_channel_id", ""), projects_root=Path(project_path).parent)
    references += performance_prompt
    project["editorial_evidence"] = evidence
    ecrire_json(project_file, project)
    if references:
        directives = construire_consignes_directives(directives) + references
    intro_mode   = project.get("intro_mode", "ai_generated")  # human_selected, ai_generated, none
    # Lire la durée depuis project.json (meta.duree_cible) avec fallback config.json
    duree = project.get("meta", {}).get("duree_cible", config.get("target_duration_minutes", 30))
    if project.get("duration_mode") == "exact" and intro_mode == "human_selected":
        from modules.human_touch.intro_library import get_intro_by_id
        from modules.video.exact_duration import probe_duration
        selected = get_intro_by_id(project.get("intro_selected_id", "")) or {}
        intro_seconds = probe_duration(selected.get("audio_path", ""), paths.FFPROBE)
        duree = float(duree) - intro_seconds / 60
        if duree < 0.5:
            raise ValueError("L'introduction ne laisse pas au moins 30 secondes pour le contenu. Augmente la durée totale.")
    project["narration_target_minutes"] = duree
    ecrire_json(project_file, project)
    script_target_wpm = int(project.get("script_target_wpm") or config.get("script_target_wpm") or 130)
    nb_chapitres = calculer_nb_chapitres(duree)

    mots_par_ch  = calculer_mots_par_chapitre(duree, nb_chapitres, script_target_wpm)

    log(f"Sujet        : {sujet}", job_id)
    log(f"Type         : {type_contenu}", job_id)
    log(f"Langue       : {langue}", job_id)
    log(f"Duree cible  : {duree} minutes", job_id)
    log(f"Budget script: {script_target_wpm} mots/minute; {mots_par_ch} mots/chapitre", job_id)

    # Vérifier si on utilise le mode "online" (tout en ligne)
    providers = choisir_providers()
    provider_plan = providers.get("plan", "local")
    provider_chapitre = providers.get("chapitre", "local")

    # Mode online : génération complète en ligne (plan + tous les chapitres)
    if provider_plan == "online" or provider_chapitre == "online":
        log("MODE ONLINE: Génération complète en ligne...", job_id)
        result, error = generer_plan_online(sujet, nb_chapitres, type_contenu, langue,
                                          directives, duree_minutes=duree, intro_mode=intro_mode)

        if result:
            chapitres = result["chapitres"]
            titres = result["titres"]

            # Créer JobStateMachine pour suivi erreurs
            job_machine = None
            try:
                sys.path.insert(0, str(paths.MODULES_DIR / "automation"))
                from job_state import JobStateMachine
                job_machine = JobStateMachine(os.path.basename(project_path), "long_video", project_dir=Path(project_path))
                job_machine.demarrer()
                job_machine.commencer_generation()
            except Exception as e:
                log(f"JobStateMachine non disponible: {e}", job_id)

            script_complet = ""
            chapitres_data = []
            generation_ok = True
            chapter_error = ""

            for ch in chapitres:
                i = int(ch["id"][2:])  # extraire le numéro du chapitre
                titre = ch["titre"]
                texte = ch["texte"]
                _prog_etape("chapitres", f"Chapitre {i}/{len(chapitres)} (online)", -1, f"Ecriture de : {titre}")

                # Phase 2: LanguageEngine integration - post-process with LanguageEngine
                # This applies linguistic rules, quality checks, and smart revision
                if LANGUAGE_ENGINE_AVAILABLE:
                    texte = _apply_language_engine(texte, langue, type_contenu, job_id)

                # Corriger les erreurs orthographiques
                texte = corriger_chapitre(texte)

                texte = _review_chapter_before_tts(
                    texte, type_contenu, langue, sujet,
                    previous_text=script_complet, job_id=job_id,
                    chapter_title=titre,
                )
                texte = _complete_chapter_length(
                    texte, mots_par_ch, sujet, titre, type_contenu, langue,
                    provider="huggingface", job_id=job_id,
                )
                if i == len(chapitres):
                    texte = _append_final_cta(texte, project, type_contenu, langue, sujet)

                ch_file = os.path.join(project_path, "chapters", f"ch{i:02d}.txt")
                try:
                    with open(ch_file, "w", encoding="utf-8") as f:
                        f.write(texte)
                    log(f"Chapitre {i} OK ({len(texte.split())} mots)", job_id)
                except Exception as e:
                    log_error(f"Echec ecriture chapitre {i}: {e}", exc_info=True, job_id=job_id)
                    if job_machine:
                        job_machine.echouer(
                            error=f"Échec écriture chapitre {i}: {e}",
                            stage="script",
                            exception=type(e).__name__,
                            context={"chapter": i, "titre": titre, "project_path": project_path},
                            recoverable=True
                        )
                    try:
                        pjson = os.path.join(project_path, "project.json")
                        data = lire_json(pjson)
                        data["etapes"]["script"] = "echec"
                        data["etapes"]["chapitres"] = "echec"
                        data["meta"]["derniere_erreur"] = {
                            "stage": "script",
                            "chapter": i,
                            "message": str(e),
                            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S")
                        }
                        ecrire_json(pjson, data)
                    except Exception as e2:
                        log(f"Impossible de mettre à jour project.json: {e2}", job_id)
                    generation_ok = False
                    chapter_error = str(e)
                    break

                if generation_ok:
                    script_complet += texte + "\n\n"
                    chapitres_data.append({
                        "id": f"ch{i:02d}",
                        "titre": titre,
                        "script_file": f"chapters/ch{i:02d}.txt",
                        "audio_file":  f"audio/ch{i:02d}.wav",
                        "image_file":  "",
                        "statut_tts":  "en_attente"
                    })

            if not generation_ok:
                log("Generation interrompue suite a une erreur de chapitre (MODE ONLINE)", job_id)
                _prog_fin("chapitres", "echec", "Echec generation chapitre")
                raise RuntimeError(f"Échec génération chapitre : {chapter_error or 'cause non précisée'}")

            with open(os.path.join(project_path, "script.txt"), "w", encoding="utf-8") as f:
                f.write(script_complet)

            mots_total = len(script_complet.split())
            duree_estimee = mots_total / max(90, script_target_wpm)
            log(f"Script complet : {mots_total} mots", job_id)
            log(f"Duree estimee  : {duree_estimee:.0f} min ({duree_estimee/60:.1f}h)", job_id)

            pjson = os.path.join(project_path, "project.json")
            data = lire_json(pjson)
            data["chapitres"] = chapitres_data
            data["etapes"]["script"] = "termine"
            data["etapes"]["chapitres"] = "termine"
            data["meta"]["duree_estimee_minutes"] = round(duree_estimee)
            ecrire_json(pjson, data)

            if job_machine:
                job_machine.terminer(message="Script généré avec succès (MODE ONLINE)")

            log("Script genere avec succes (MODE ONLINE)!", job_id)
            return
        else:
            log_error(f"Echec mode online: {error}", job_id=job_id)
            log("Fallback sur mode local...", job_id)
            # Puis continue avec le mode local ci-dessous

    # Mode local/huggingface classique
    ecrire_json(os.path.join(project_path, "project.json"),
        {**project, "etapes": {**project["etapes"], "script": "en_cours"}})

    # Créer un JobStateMachine tôt pour le suivi d'erreurs et la reprise
    job_machine = None
    try:
        sys.path.insert(0, str(paths.MODULES_DIR / "automation"))
        from job_state import JobStateMachine
        job_machine = JobStateMachine(os.path.basename(project_path), "long_video", project_dir=Path(project_path))
        job_machine.demarrer()
        job_machine.commencer_generation()
    except Exception as e:
        log(f"JobStateMachine non disponible: {e}", job_id)

    log("Generation du plan...", job_id)
    _prog_etape("plan", "Generation du plan", -1, "Plan du script en cours...")

    # Reprise : si plan.json existe deja (relance apres coupure), on le reutilise
    # au lieu de le regenérer (~8 min CPU) — ca garde aussi les memes titres de
    # chapitres que le run interrompu.
    plan_path = os.path.join(project_path, "plan.json")
    plan = None
    if os.path.exists(plan_path):
        try:
            with open(plan_path, "r", encoding="utf-8") as f:
                _plan_data = json.load(f)
            titres = _plan_data.get("chapitres", [])
            if titres:
                plan = {"chapitres": titres}
                log(f"Plan reutilise depuis plan.json : {len(titres)} chapitres", job_id)
            else:
                log("plan.json vide, regeneration...", job_id)
        except Exception as e:
            log(f"plan.json illisible ({e}), regeneration...", job_id)
            plan = None

    if plan is None:
        plan = generer_plan(sujet, nb_chapitres, type_contenu, langue, directives)
        titres = plan["chapitres"]
        log(f"Plan genere : {len(titres)} chapitres", job_id)
        # Sauvegarder le plan pour une eventuelle reprise (economise ~8 min CPU)
        try:
            ecrire_json(plan_path, {"chapitres": titres})
        except Exception as e:
            log(f"Plan non sauvegarde: {e}", job_id)
    _prog_fin("plan", "termine", "Plan genere")

    if job_machine:
        job_machine.script_pret(message="Plan généré - début chapitres")

    script_complet = ""
    chapitres_data = []
    generation_ok = True
    chapter_error = ""

    for i, titre in enumerate(titres, 1):
        ch_file = os.path.join(project_path, "chapters", f"ch{i:02d}.txt")
        _prog_etape("chapitres", f"Chapitre {i}/{len(titres)}", -1, f"Ecriture de : {titre}")

        # Une reprise ne réutilise pas un fichier vide, tronqué ou illisible.
        # Les chapitres valides suivants restent intacts : seul celui qui est
        # invalide est régénéré à partir du plan sauvegardé.
        try:
            from modules.automation.resume_validation import chapter_text_valid
            chapter_ok = chapter_text_valid(ch_file)
        except Exception:
            chapter_ok = os.path.exists(ch_file) and os.path.getsize(ch_file) > 40

        if chapter_ok:
            log(f"Chapitre {i} deja genere et valide, on saute.", job_id)
            with open(ch_file, "r", encoding="utf-8") as f:
                texte = f.read()
            # A structurally valid checkpoint is not automatically editorially
            # valid. Recheck it on every resume before keeping it in the script.
            texte = corriger_chapitre(texte)
            if type_contenu == "priere":
                config_guard = config.get("content_guard", {}) or {}
                texte = reecrire_si_necessaire(
                    texte, langue, config_guard,
                    config_guard.get("MAX_CONTENT_REWRITE_ATTEMPTS", 2),
                )
            texte = _review_chapter_before_tts(
                texte, type_contenu, langue, sujet,
                previous_text=script_complet, job_id=job_id,
                chapter_title=titre,
            )
        else:
            if os.path.exists(ch_file):
                log(f"Chapitre {i} present mais invalide : regeneration.", job_id)
            try:
                log(f"Generation chapitre {i}/{len(titres)} : {titre}", job_id)
                texte = generer_chapitre(
                    sujet, i, len(titres), titre, mots_par_ch, type_contenu,
                    langue, directives, intro_mode,
                    previous_context=script_complet[-1400:] if script_complet else "",
                )

                # Phase 2: LanguageEngine integration - post-process with LanguageEngine
                # This applies linguistic rules, quality checks, and smart revision
                if LANGUAGE_ENGINE_AVAILABLE:
                    texte = _apply_language_engine(texte, langue, type_contenu, job_id)

                # Corriger les erreurs orthographiques
                texte = corriger_chapitre(texte)

                # Content Intent Guard - verification et réécriture bornée (prières)
                if type_contenu == "priere":
                    # Lire config pour content_guard
                    config_guard = config.get("content_guard", {}) if 'config' in locals() else {}
                    if not config_guard:
                        try:
                            config_guard = lire_json(str(paths.config_path())).get("content_guard", {})
                        except:
                            config_guard = {}

                    # Vérifier et réécrire si nécessaire
                    texte = reecrire_si_necessaire(texte, langue, config_guard,
                                                   config_guard.get("MAX_CONTENT_REWRITE_ATTEMPTS", 2))

                texte = _review_chapter_before_tts(
                    texte, type_contenu, langue, sujet,
                    previous_text=script_complet, job_id=job_id,
                    chapter_title=titre,
                )

                nb_mots = len(texte.split())
                with open(ch_file, "w", encoding="utf-8") as f:
                    f.write(texte)
                log(f"Chapitre {i} OK ({nb_mots} mots)", job_id)
            except Exception as e:
                # Échec génération chapitre - marquer projet comme échoué
                log_error(f"Echec generation chapitre {i}: {e}", exc_info=True, job_id=job_id)
                if job_machine:
                    job_machine.echouer(
                        error=f"Échec génération chapitre {i}: {e}",
                        stage="script",
                        exception=type(e).__name__,
                        context={"chapter": i, "titre": titre, "project_path": project_path},
                        recoverable=True
                    )
                # Mettre à jour project.json avec l'erreur
                try:
                    pjson = os.path.join(project_path, "project.json")
                    data = lire_json(pjson)
                    data["etapes"]["script"] = "echec"
                    data["etapes"]["chapitres"] = "echec"
                    data["meta"]["derniere_erreur"] = {
                        "stage": "script",
                        "chapter": i,
                        "message": str(e),
                        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S")
                    }
                    ecrire_json(pjson, data)
                except Exception as e2:
                    log(f"Impossible de mettre à jour project.json: {e2}", job_id)
                generation_ok = False
                chapter_error = str(e)
                break

        if generation_ok:
            # Also enforce the word budget when resuming an already-saved
            # chapter; valid files from an older run may still be too short.
            texte = _complete_chapter_length(
                texte, mots_par_ch, sujet, titre, type_contenu, langue,
                provider="huggingface" if provider_chapitre == "huggingface" else "local",
                job_id=job_id,
            )
            # Length completion can append fresh model text. It must pass the
            # same strict checks as the original chapter before being saved.
            texte = corriger_chapitre(texte)
            texte = _review_chapter_before_tts(
                texte, type_contenu, langue, sujet,
                previous_text=script_complet, job_id=job_id,
                chapter_title=titre,
            )
            if i == len(titres):
                texte = _append_final_cta(texte, project, type_contenu, langue, sujet)
            with open(ch_file, "w", encoding="utf-8") as f:
                f.write(texte)
            script_complet += texte + "\n\n"
            chapitres_data.append({
                "id": f"ch{i:02d}",
                "titre": titre,
                "script_file": f"chapters/ch{i:02d}.txt",
                "audio_file":  f"audio/ch{i:02d}.wav",
                "image_file":  "",
                "statut_tts":  "en_attente"
            })

    if not generation_ok:
        log("Generation interrompue suite a une erreur de chapitre", job_id)
        _prog_fin("chapitres", "echec", "Echec generation chapitre")
        # ``main()`` est aussi appelée depuis le serveur web. Un SystemExit(1)
        # masquait l'exception réelle dans l'interface sous le seul message
        # « Erreur: 1 ». Une exception normale est récupérée par le pipeline
        # et conserve la raison exacte dans le projet récupérable.
        raise RuntimeError(f"Échec génération chapitre : {chapter_error or 'cause non précisée'}")

    with open(os.path.join(project_path, "script.txt"), "w", encoding="utf-8") as f:
        f.write(script_complet)

    mots_total    = len(script_complet.split())
    duree_estimee = mots_total / max(90, script_target_wpm)
    log(f"Script complet : {mots_total} mots", job_id)
    log(f"Duree estimee  : {duree_estimee:.0f} min ({duree_estimee/60:.1f}h)", job_id)

    # Content Intent Guard - Validation LLM finale sur le script assemblé (prières)
    if type_contenu == "priere":
        log("Validation finale du script par Content Intent Guard (LLM)...", job_id)
        # Le CTA standard est volontairement destiné au public, tandis que le
        # garde-fou vérifie la prière adressée à Dieu. Ne pas dégrader le score
        # spirituel pour une formule explicitement demandée et normalisée.
        from modules.content.prayer_cta import without_prayer_cta
        validation = valider_priere_llm(
            without_prayer_cta(script_complet, langue, sujet, _project_channel_name(project)), langue
        )
        purete_finale = validation.get("purete", 100)
        verdict = validation.get("verdict", "ACCEPTED")
        raisons = validation.get("raisons", [])
        log_guard(verdict, "FINAL_VALIDATION", purete_finale / 100.0,
                  "; ".join(raisons) if raisons else "Script validé", "validate")
        log(f"  Validation finale : {verdict} (purete={purete_finale})", job_id)
        if raisons:
            for r in raisons:
                log(f"    - {r}", job_id)

    pjson = os.path.join(project_path, "project.json")
    data  = lire_json(pjson)
    data["chapitres"]                    = chapitres_data
    data["etapes"]["script"]             = "termine"
    data["etapes"]["chapitres"]          = "termine"
    data["meta"]["duree_estimee_minutes"] = round(duree_estimee)
    data["meta"]["content_purete"]       = purete_finale if type_contenu == "priere" else 100
    if type_contenu == "priere":
        data["meta"]["prayer_cta"] = True
    ecrire_json(pjson, data)

    # Export pour revue script (checkpoint)
    try:
        exporter_chapitres_pour_revue(project_path)
        log("Export revue script effectué", job_id)
    except Exception as e:
        log(f"Export revue script échoué: {e}", job_id)

    _prog_fin("chapitres", "termine", "Script complet genere")
    log("Script genere avec succes !", job_id)

if __name__ == "__main__":
    main()
