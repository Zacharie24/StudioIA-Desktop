import json, os, sys, requests, subprocess, random, shutil, re, time, multiprocessing
from pathlib import Path

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent
    while not (_rac / "core" / "paths.py").exists() and _rac.parent != _rac:
        _rac = _rac.parent
    sys.path.insert(0, str(_rac))
    from core import paths

from core.profiles.content_profiles import normalize_content_type

# Import correcteur orthographique
sys.path.insert(0, str(paths.MODULES_DIR / "brain"))
try:
    from spelling_corrector import corriger_texte
except ImportError:
    def corriger_texte(texte):
        return texte

# Content Intent Guard - detection & rewrite for meta/AI references
try:
    from modules.brain.content_guard import verifier_texte, reecrire_si_necessaire, valider_priere_llm, log_guard
except ImportError:
    def verifier_texte(texte, langue, config):
        return {"ok": True, "purete": 100, "violations": [], "categories": []}
    def reecrire_si_necessaire(texte, langue, config, max_essais=2):
        return texte
    def valider_priere_llm(texte, langue):
        return {"purete": 100, "verdict": "ACCEPTED", "raisons": []}
    def log_guard(statut, categorie, confiance, raison, action):
        pass

try:
    from modules.content.intent_guard import editorial_contract, rewrite_if_needed as rewrite_editorial
except ImportError:
    def editorial_contract(content_type, language, subject=""):
        return ""
    def rewrite_editorial(text, content_type, language, subject, max_attempts=2):
        return {"text": text, "ok": True, "issues": [], "revisions": 0}

# Import style pasteur (intros immersives, repetitions guidees, outros de benediction)
try:
    from style_pasteur import bloc_style_pasteur
except ImportError:
    def bloc_style_pasteur(cle, langue="fr"):
        return ""

# Import voix_config - support pour module et mode direct
try:
    from ..tts.voix_config import VOIX_MAP_SHORTS
except (ImportError, ValueError):
    # En mode direct (python generate_shorts.py)
    parent = Path(__file__).parent.parent
    sys.path.insert(0, str(parent))
    from tts.voix_config import VOIX_MAP_SHORTS

# Import ComposIA pour la musique de fond
try:
    from ..audio.composia import generer_musique_fond, preparer_audio_pour_video
except (ImportError, ValueError):
    # En mode direct
    composia_path = paths.MODULES_DIR / "audio"
    sys.path.insert(0, str(composia_path))
    from composia import generer_musique_fond, preparer_audio_pour_video

FFMPEG = str(paths.FFMPEG)
MUSIC_DIR = str(paths.MUSIC_DIR)


def _composia_worker(result_queue, project_path, prompt, duration):
    """Exécute ComposIA hors du thread web afin qu'un blocage soit isolable."""
    try:
        result_queue.put(generer_musique_fond(
            projet_path=project_path, prompt=prompt, nom="musique_fond", duree_cible=duration
        ))
    except BaseException as exc:
        result_queue.put({"succes": False, "error": f"{type(exc).__name__}: {exc}"})


def _generer_composia_avec_delai(project_path, prompt, duration, timeout_seconds=300):
    """Retourne le résultat ComposIA ou None après un délai strict.

    ComposIA/Ollama peut attendre indéfiniment. Un processus isolé permet de
    l'arrêter réellement sans bloquer le job, l'annulation, ni le serveur web.
    """
    # Un processus ``spawn`` ne peut pas réimporter un programme lancé depuis
    # stdin / ``python -c`` (diagnostics, ordonnanceur et certains launchers
    # Windows). Dans ce cas le connecteur Next garde déjà son propre timeout
    # subprocess : l'appeler directement est sûr et évite un faux échec.
    main_file = getattr(sys.modules.get("__main__"), "__file__", None)
    if not main_file or str(main_file).startswith("<"):
        return generer_musique_fond(
            projet_path=str(project_path), prompt=prompt,
            nom="musique_fond", duree_cible=duration,
        )

    context = multiprocessing.get_context("spawn")
    result_queue = context.Queue(maxsize=1)
    process = context.Process(
        target=_composia_worker,
        args=(result_queue, str(project_path), prompt, duration), daemon=True
    )
    process.start()
    process.join(max(5, int(timeout_seconds)))
    if process.is_alive():
        process.terminate()
        process.join(5)
        log(f"  ComposIA dépasse {timeout_seconds}s : repli musique locale")
        return None
    try:
        return result_queue.get_nowait()
    except Exception:
        return None

# Encodage robuste de la sortie du processus : le pack TTS et les logs peuvent
# contenir '✓' (U+2713) / '⚠' (U+26A0) qui lèvent UnicodeEncodeError en cp1252
# selon la console du backend (mode installé ou console cmd). On force UTF-8
# (errors=replace) pour que la génération ne crashe jamais à l'impression.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def log(msg):
    print(f"[SHORTS] {msg}")

def lire_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)

def ecrire_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def ollama(prompt, modele="mistral"):
    """Appelle le LLM central sans masquer une panne en texte vide.

    Le nom est conservé pour compatibilité avec l'ancien pipeline, mais le
    fournisseur réel est celui configuré dans ``modules.llm`` (Ollama, HF,
    OpenAI…).  Avant cette protection, toute exception était transformée en
    ``""`` ; le contrôle éditorial signalait ensuite seulement ``EMPTY``, ce
    qui cachait complètement la vraie cause et empêchait la récupération.
    """
    try:
        try:
            from llm import appeler_llm
        except ImportError:
            sys.path.insert(0, str(Path(__file__).parent.parent))
            from llm import appeler_llm
        response = appeler_llm(prompt, modele=modele, temperature=0.8)
        response = str(response or "").strip()
        if not response:
            raise RuntimeError(
                "Le fournisseur de texte a répondu sans aucun contenu exploitable."
            )
        return response
    except Exception as e:
        log(f"Ollama erreur : {e}")
        # Ne jamais faire passer une panne fournisseur pour un script vide :
        # le job affichera alors le diagnostic réel et pourra être relancé
        # proprement par le mécanisme de récupération.
        raise RuntimeError(f"Génération du script indisponible : {e}") from e

def nettoyer_intro_ia(texte):
    """
    Supprime les intros typiques IA qui trainent encore dans le texte genere.
    Coupe tout jusqu'a la premiere phrase 'humaine'.
    """
    if not texte:
        return texte

    # Patterns d'intro IA a supprimer (debut du texte)
    patterns_intro_ia = [
        r'^(?:Dans\s+(?:notre|ce|votre)\s+short[^,]*,\s*)',
        r'^(?:Dans\s+cette\s+video[^,]*,\s*)',
        r'^(?:Aujourd\'hui[^,]*,\s*(?:nous allons|je vais|on va)[^,]*,\s*)',
        r'^(?:Nous\s+(?:allons|avons)\s+(?:partager|voir|decouvrir)[^,]*,\s*)',
        r'^(?:Je\s+vais\s+(?:vous\s+)?(?:parler|montrer|presenter)[^,]*,\s*)',
        r'^(?:On\s+va\s+(?:voir|discuter|parler)[^,]*,\s*)',
        r'^(?:Here\s+(?:is|\'s)\s+what\s+we\s+will[^,]*,\s*)',
        r'^(?:In\s+(?:this|our)\s+short[^,]*,\s*)',
        r'^(?:Today\s+we(?:\'ll|\s+will)[^,]*,\s*)',
    ]

    texte_clean = texte.strip()

    # Appliquer chaque pattern
    for pattern in patterns_intro_ia:
        match = re.match(pattern, texte_clean, re.IGNORECASE)
        if match:
            texte_clean = texte_clean[match.end():].strip()
            log(f"  Intro IA supprimee: '{match.group()[:50]}...'")
            break  # Un seul pattern a la fois

    # Aussi, couper si le texte commence par "Dans notre short intitule..."
    # pattern plus specifique
    if re.match(r'^(?:Dans\s+(?:notre|ce)\s+short\s+intitule\s+["""])[^"""]*["""]', texte_clean, re.IGNORECASE):
        # Trouver la fin de cette phrase (point ou virgule)
        fin_phrase = re.search(r'[.,]', texte_clean)
        if fin_phrase:
            texte_clean = texte_clean[fin_phrase.end()+1:].strip()
            log(f"  Intro IA 'Dans notre short intitule...' supprimee")

    return texte_clean

def generer_plan_shorts(sujet, nb_shorts, type_contenu, langue, references_chaine=""):
    type_contenu = normalize_content_type(type_contenu)
    langue_nom = "francais" if langue == "fr" else "anglais"
    prompt = f"""Tu es un createur de contenu YouTube Shorts.
Sujet central : "{sujet}"
Type : {type_contenu}
Langue : {langue_nom}
Genere exactement {nb_shorts} titres de Shorts DIFFERENTS et UNIQUES sur ce sujet.
Chaque Short doit avoir un angle different et captivant.
Reponds UNIQUEMENT en JSON valide :
{{"shorts": ["Titre 1", "Titre 2", "Titre 3"]}}"""
    
    try:
        try:
            from llm import appeler_llm
        except ImportError:
            sys.path.insert(0, str(Path(__file__).parent.parent))
            from llm import appeler_llm
        from modules.content.natural_style import natural_style
        texte = appeler_llm(prompt + "\n" + natural_style(langue, type_contenu) + "\n" + references_chaine, modele="mistral", temperature=0.9)
        debut = texte.find("{")
        fin   = texte.rfind("}") + 1
        titres = json.loads(texte[debut:fin])["shorts"]
        # Ollama ne respecte pas toujours « exactement N » : on clamp au compte demande
        return titres[:nb_shorts] if nb_shorts > 0 else titres
    except:
        return [f"{sujet} - Short {i+1}" for i in range(nb_shorts)]

def _verifier_francais_priere_short(texte):
    """Bloque les erreurs manifestes avant TTS et upload."""
    motifs = {
        "grammaire: fais si que": r"\bfais\s+si\s+qu[’']", "formule incomplète: te bénisse": r"\bte\s+b[ée]nisse\b",
        "anglicisme: solace": r"\bsolace\b", "mot artificiel: conforteur": r"\bconforteur\b",
        "adresse ambiguë: fille de lumière": r"\bfille\s+de\s+lumi[eè]re\b",
        "mot artificiel: guideuse": r"\bguideuse\b",
        "citation biblique déformée": r"viens\s+[àa]\s+mo[iï]|demande\s*,\s*demande",
    }
    erreurs = [nom for nom, motif in motifs.items() if re.search(motif, texte, re.I)]
    if texte.count("«") != texte.count("»") or texte.count('"') % 2:
        erreurs.append("guillemets non fermés")
    # Filet lexical : le modèle ne doit pas créer de néologismes. Les noms
    # propres bibliques et les mots très courts ne sont pas concernés.
    try:
        from wordfreq import zipf_frequency
        autorises = {"seigneur", "jésus", "christ", "psaume", "amen", "dieu", "moïse", "david"}
        mots = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]{6,}", texte)
        inconnus = sorted({mot.lower() for mot in mots
                           if mot.lower() not in autorises and zipf_frequency(mot.lower(), "fr") < 1.35})
        if inconnus:
            erreurs.append("vocabulaire français invalide: " + ", ".join(inconnus[:4]))
    except Exception:
        pass
    return erreurs


def normaliser_references_bibliques(texte):
    """Développe les abréviations pour que le TTS les lise naturellement."""
    livres = {
        r"\bPs\.?\s*(?=\d)": "Psaume ", r"\bJn\.?\s*(?=\d)": "Jean ",
        r"\bMt\.?\s*(?=\d)": "Matthieu ", r"\bMc\.?\s*(?=\d)": "Marc ",
        r"\bLc\.?\s*(?=\d)": "Luc ", r"\bRm\.?\s*(?=\d)": "Romains ",
        r"\b1\s*Cor\.?\s*(?=\d)": "Première Corinthiens ",
        r"\b2\s*Cor\.?\s*(?=\d)": "Deuxième Corinthiens ",
    }
    for motif, remplacement in livres.items():
        texte = re.sub(motif, remplacement, texte, flags=re.I)
    return texte


def _verifier_meditation_psaume(texte, titre=""):
    if not re.search(r"psaume", texte + " " + titre, re.I):
        return []
    erreurs = []
    if not re.search(r"\bPsaume\s+\d{1,3}(?:\s*[:;,]\s*\d+)?", texte, re.I):
        erreurs.append("Psaume annoncé sans référence précise")
    marqueurs = r"il est écrit|la Parole dit|nous lisons|ce psaume nous rappelle|le psalmiste|«[^»]{12,}»"
    if not re.search(marqueurs, texte, re.I):
        erreurs.append("Psaume annoncé sans citation ni méditation")
    return erreurs


def _bloc_commentaires(contexte):
    """
    Injecte les besoins agrégés des spectateurs comme contexte éditorial.
    La prière reste collective et ne désigne jamais un demandeur précis.
    """
    if not contexte or not str(contexte).strip():
        return ""
    return f"""BESOINS DE L'AUDIENCE REPÉRÉS DANS LES COMMENTAIRES — CONTEXTE ÉDITORIAL :
Utilise les thèmes anonymisés ci-dessous pour choisir un angle qui intéresse
plusieurs personnes. Écris une prière destinée à toute l'audience : prie Dieu
pour « celles et ceux qui traversent… », ou formule le besoin au pluriel.
Ne transforme pas la demande d'un commentateur en vidéo nominative ou en
message adressé directement à lui. N'inclus ni nom, @handle, identifiant,
citation exacte, ni détail personnel identifiable. Ne promets aucun résultat
médical, financier ou autre. Le titre reste général et utile à l'audience.
{str(contexte).strip()[:1500]}
"""

def generer_script_short(titre, sujet, type_contenu, langue, duree_secondes=60, contexte_commentaires="", references_chaine=""):
    type_contenu = normalize_content_type(type_contenu)
    # Les voix françaises mesurées lisent ~124–137 mots/min. Cette marge
    # empêche un Short de dépasser la durée demandée.
    mots_cible = max(45, int(duree_secondes * 1.55))
    mots_max = max(mots_cible + 8, int(duree_secondes * 1.70))
    # L'outro est ajoutée après les garde-fous : le modèle n'a donc pas le
    # droit de l'oublier, tout en gardant la durée réelle du Short sous contrôle.
    cta_words = 0
    if type_contenu == "priere":
        from modules.content.prayer_cta import cta_word_count
        cta_words = cta_word_count(langue)
        mots_cible = max(35, mots_cible - cta_words)
        mots_max = max(mots_cible + 6, mots_max - cta_words)

    if type_contenu == "priere":
        style = "une courte prière chrétienne protestante, collective, sincère et destinée à toute l'audience"
    elif type_contenu == "storytelling":
        style = "une histoire courte captivante avec debut, tension et resolution"
    elif type_contenu == "kids_story":
        style = "une histoire originale, douce et joyeuse pour enfants de 5 à 8 ans, avec un personnage cohérent, un petit problème sans danger, de l'entraide et une fin rassurante"
    elif type_contenu == "fun_facts":
        style = "des faits étonnants exacts, vérifiables et expliqués sans exagération"
    elif type_contenu == "educational":
        style = "une explication pédagogique claire avec un exemple concret"
    elif type_contenu == "documentary":
        style = "une narration documentaire précise, visuelle et factuelle"
    else:
        style = "un contenu court et engageant"

    # CONSIGNE LINGUISTIQUE STRICTE POUR FORCER LE FRANCAIS
    if langue == "fr":
        consigne_langue = """CRITICAL LANGUAGE RULE - LECTURE OBLIGATOIRE:
- TU DOIS ECRIRE EXCLUSIVEMENT EN FRANCAIS
- JAMAIS de mots ou phrases en anglais
- Si tu utilises un mot anglais par erreur, CORRIGE-LE IMMEDIATEMENT
- Tout le texte doit etre en francais, point final."""
    else:
        consigne_langue = """CRITICAL LANGUAGE RULE - MANDATORY READING:
- YOU MUST WRITE EXCLUSIVELY IN ENGLISH
- NO French words or phrases whatsoever
- Correct any French errors immediately
- All text must be in English, period."""

    # CONSIGNES ANTI-IA POUR SHORTS — FORCER LE STYLE HUMAIN
    if langue == "fr":
        regles_humain = """REGLES CRITIQUES — TEXTE HUMAIN, PAS D'IA:

1. JAMAIS de phrase de presentation du genre:
   - "Dans ce short, nous allons..."
   - "Dans notre short intitule ..., nous partagerons..."
   - "Aujourd'hui, je vais vous presenter..."
   - "Dans cette video, on va parler de..."
   - "Voici ce que nous allons decouvrir..."

2. COMMENCE DIRECTEMENT PAR LE COEUR DU SUJET:
   - Une question percutante qui interpelle
   - Une verite biblique forte (pour les prieres)
   - Une situation concrete que le spectateur vit
   - Un constat brutal et honeste

3. EXEMPLES D'INTROS HUMAINES (pas IA):
   - "Tu te reveilles a 3h du matin, le coeur qui bat trop vite..."
   - "Seigneur, je viens devant toi pour tous ceux qui..."
   - "La peur ne dort jamais la nuit. Elle revient toujours."
   - "Combien de fois as-tu essaye de prier mais les mots ne venaient pas ?"

4. INTERDIT: les mots "nous partagerons", "nous allons", "dans ce short", "dans cette video", "je vais vous montrer", "on va decouvrir"

5. Style: comme si tu parlais a un ami proche, pas comme une presentation corporate.

6. JAMAIS de trace de production automatique ni de date:
   - INTERDIT: "genere automatiquement", "automatiquement", "généré", "par une IA", "par intelligence artificielle", "profil", "communauté", "abonnes", "en ligne"
   - INTERDIT: toute date (jour, mois, annee, "en ce 9 août", "aujourd'hui le", "en 2026") — la video est intemporelle
   - INTERDIT: "voici la version finalisee", "bonjour cher ami", "je te partage une priere", "c'est tout pour aujourd'hui", "n'oublie pas de t'abonner"
- Le texte ne doit contenir NI date NI mention du fait qu'il est genere par un logiciel ou une intelligence artificielle."""
    else:
        regles_humain = """CRITICAL RULES — HUMAN TEXT, NOT AI:

1. NEVER use presentation sentences like:
   - "In this short, we will share..."
   - "Today, I'm going to present..."
   - "In this video, we'll talk about..."
   - "Here's what we'll discover..."

2. START DIRECTLY WITH THE HEART OF THE TOPIC:
   - A powerful question that hits
   - A biblical truth (for prayers)
   - A concrete situation the viewer lives
   - A blunt honest observation

3. HUMAN INTRO EXAMPLES (not AI):
   - "You wake up at 3am, heart racing, mind spinning..."
   - "Lord, I come before you for everyone who..."
   - "Fear never sleeps at night. It always comes back."
   - "How many times have you tried to pray but the words wouldn't come?"

4. FORBIDDEN: "we will share", "we're going to", "in this short", "in this video", "I'm going to show you", "we'll discover"

5. Style: like talking to a close friend, not a corporate presentation."""

    # Style pasteur : intros immersives, repetitions guidees, outros de
    # benediction. Varie par short (graine titre+sujet) pour que chaque priere
    # soit differente, meme au sein d'un meme sujet.
    bloc_style = ""
    if type_contenu == "priere":
        bloc_style = bloc_style_pasteur(f"{titre}::{sujet}", langue)

    prompt = f"""{consigne_langue}

{regles_humain}
{_bloc_commentaires(contexte_commentaires)}

{bloc_style}

{editorial_contract(type_contenu, langue, sujet)}

Tu es un createur YouTube Shorts.
Titre du Short : "{titre}"
Sujet central : "{sujet}"
Style : {style}
Langue : {"francais" if langue == "fr" else "anglais"}
Écris entre {max(35, mots_cible - 6)} et {mots_max} mots, jamais davantage.
Style oral, dynamique, comme si tu parlais a un ami.
Pas de titres, pas de markdown, texte continu uniquement.
Utilise exclusivement des mots attestés du français courant ou du vocabulaire biblique français.
Ne mentionne aucun Psaume, psaume, verset ni « le psalmiste » sauf si le titre contient déjà une référence biblique précise ; n'invente jamais de référence.
N'invente aucun mot, aucun féminin/masculin artificiel et aucun anglicisme :
interdit notamment « guideuse », « conforteur », « fille de lumière », « solace ».
Pour tout contenu factuel, documentaire ou pédagogique : n'invente aucun chiffre,
date, citation, témoin, source ou spécialiste. Retire une affirmation incertaine
plutôt que de la présenter comme un fait.
COMMENCE DIRECTEMENT PAR LE SUJET — JAMAIS par une phrase d'introduction ou de presentation."""

    from modules.content.natural_style import natural_style
    script = ollama(prompt + "\n" + natural_style(langue, type_contenu) + "\n" + references_chaine)
    if not script.strip():
        # Défense supplémentaire si un fournisseur non conforme renvoie une
        # valeur vide sans lever d'exception.
        raise RuntimeError(
            "Génération du script vide : le fournisseur de texte n'a produit aucun contenu."
        )
    # Correction orthographique (fautes FR + mots anglais qui fuient)
    if langue == "fr":
        script = corriger_texte(script)

    # Content Intent Guard - verification et réécriture bornée (prières)
    if type_contenu == "priere":
        # Lire config pour content_guard
        config_guard = {}
        try:
            config_path = str(paths.config_path())
            with open(config_path, "r", encoding="utf-8-sig") as f:
                import json
                config_guard = json.load(f).get("content_guard", {})
        except:
            pass

        if config_guard.get("enabled", True):
            # Vérifier et réécrire si nécessaire
            script = reecrire_si_necessaire(script, langue, config_guard,
                                           config_guard.get("MAX_CONTENT_REWRITE_ATTEMPTS", 2))

    # Le contrôle historique bloque seulement les références méta. Ce contrat
    # couvre aussi langue, cohérence du locuteur et adresse à Dieu.
    review = rewrite_editorial(script, type_contenu, langue, sujet, max_attempts=2)
    script = review["text"]
    if not review["ok"]:
        # ``modules.content.intent_guard`` retourne des dataclasses ``Issue``;
        # l'ancienne façade retourne des dictionnaires. Accepter les deux
        # formats évite qu'un refus éditorial normal se transforme en crash.
        def _issue_code(issue):
            if isinstance(issue, dict):
                return str(issue.get("code") or "CONTENU_INVALIDE")
            return str(getattr(issue, "code", "CONTENU_INVALIDE"))
        details = ", ".join(_issue_code(issue) for issue in review["issues"][:4])
        raise ValueError(f"Script refusé avant TTS : {details}")

    words = re.findall(r"[\wÀ-ÖØ-öø-ÿ]+(?:['’\-][\wÀ-ÖØ-öø-ÿ]+)*", script, flags=re.UNICODE)
    if len(words) > mots_max:
        sentences = re.split(r"(?<=[.!?…])\s+", script)
        kept, count = [], 0
        for sentence in sentences:
            sentence_words = re.findall(r"[\wÀ-ÖØ-öø-ÿ]+(?:['’\-][\wÀ-ÖØ-öø-ÿ]+)*", sentence, flags=re.UNICODE)
            if kept and count + len(sentence_words) > mots_max:
                break
            kept.append(sentence)
            count += len(sentence_words)
        script = " ".join(kept).strip()
        if type_contenu == "priere" and not re.search(r"\bamen[.!…]?$", script, re.I):
            script = script.rstrip(" .") + ". Amen."

    # Nettoyage des intros IA residuelles (post-guard pour ne pas cacher les violations)
    script = normaliser_references_bibliques(nettoyer_intro_ia(script))
    erreurs_fr = _verifier_francais_priere_short(script) if langue == "fr" and type_contenu == "priere" else []
    erreurs_fr += _verifier_meditation_psaume(script, titre) if type_contenu == "priere" else []
    if erreurs_fr:
        correction = ollama(
            "Réécris cette courte prière en français chrétien naturel et correct. "
            "Conserve le sens, adresse-toi uniquement à Dieu. N'invente jamais de référence biblique. "
            "Sans référence de Psaume précise déjà présente dans le titre, retire toutes les mentions de Psaume, "
            "de psalmiste et les citations bibliques non vérifiées. Avec une référence précise, médite réellement ce passage. "
            "et réponds uniquement avec le texte corrigé.\n\n" + script
        )
        if correction:
            script = correction.strip()
        script = normaliser_references_bibliques(script)
        erreurs_fr = _verifier_francais_priere_short(script) + _verifier_meditation_psaume(script, titre)
        if erreurs_fr:
            raise ValueError("Script français refusé avant TTS : " + ", ".join(erreurs_fr))
    if type_contenu == "priere":
        from modules.content.prayer_cta import append_prayer_cta
        script = append_prayer_cta(script, langue, f"{titre}|{sujet}")
    else:
        from modules.content.engagement_cta import append_final_engagement
        script = append_final_engagement(
            script, type_contenu, langue, seed=f"{titre}|{sujet}"
        )
    return script

def _run_tts_script(texte, output_wav, moteur, voix, nom_fichier="short_audio", hf_voice_route=None,
                   hf_wait_for_network=False):
    if str(moteur).lower() not in {"huggingface", "hf"}:
        try:
            from modules.tts.run_tts import _publish_tts_runtime
            _publish_tts_runtime(output_wav, moteur, voix, "running", f"Synthèse du Short en cours avec {moteur}.")
        except Exception:
            pass
    """Execute une generation TTS (XTTS, Edge, Piper, F5-TTS).
    PYTHONIOENCODING=utf-8 : le pack imprime '✓' (U+2713) en console, ce qui
    lève UnicodeEncodeError en cp1252 sur Windows → on force l'encodage UTF-8
    du sous-processus pour que la génération aboutisse.
    Retourne True si le .wav a bien été produit."""

    # Configuration cloud explicite : ne pas charger XTTS/Piper sur ce PC si
    # l'utilisateur a demandé Hugging Face. Sans modèle TTS compatible, on
    # échoue proprement au lieu de basculer silencieusement en local.
    _run_tts_script.last_error = ""
    if str(moteur or "").lower() in {"huggingface", "hf"}:
        try:
            from modules.tts.hf_cloud import generate_huggingface_tts
            config = paths.lire_config() or {}
            config["tts"] = dict(config.get("tts") or {})
            config["tts"]["hf_voice_route"] = hf_voice_route or "personal_then_public"
            config["tts"]["hf_wait_for_network"] = bool(hf_wait_for_network)
            generate_huggingface_tts(texte, output_wav, config, voice_key=voix)
            return os.path.isfile(output_wav) and os.path.getsize(output_wav) > 44
        except Exception as exc:
            _run_tts_script.last_error = str(exc)
            log(f"Hugging Face TTS échoué — aucun fallback vocal lancé : {exc}")
            return False

    # --- Moteurs créoles locaux : routing direct ---
    if moteur == "mms_ht":
        try:
            from modules.tts.mms_ht_engine import generate
            return bool(generate(texte, output_wav, rate=0.90))
        except Exception as e:
            log(f"MMS créole: {e}"); return False
    if moteur == "vits_ht":
        try:
            from modules.tts.vits_ht_engine import generate
            return bool(generate(texte, output_wav))
        except Exception as e:
            log(f"VITS créole: {e}"); return False

    if moteur in {"elevenlabs", "eleven"}:
        try:
            from modules.tts.elevenlabs_engine import generate
            return bool(generate(texte, output_wav, voice_id=voix))
        except Exception as e:
            log(f"ElevenLabs: {e}"); return False

    # --- F5-TTS : routing direct (pas via pack XTTS/tts_total) ---
    if moteur == "f5tts":
        try:
            # Import différé pour éviter circular import
            sys.path.insert(0, str(Path(__file__).parent.parent / "tts"))
            from f5tts_engine import is_f5tts_available, generer_audio_f5tts_avec_fallback
        except (ImportError, Exception):
            log("F5-TTS non disponible (module absent ou pack manquant)")
            return False

        if not is_f5tts_available():
            log("Pack F5-TTS absent — impossible de générer")
            return False

        log(f"  Routing Shorts vers F5-TTS (voix={voix})")
        wav = generer_audio_f5tts_avec_fallback(
            texte, output_wav,
            voice_key=voix,
            langue="ht",  # F5-TTS créole haïtien
            retry_count=2
        )
        if wav:
            return True
        log("  F5-TTS échoué pour ce Short — fallback géré par l'appelant")
        return False

    # --- XTTS / Edge / Piper : code existant via pack XTTS ---
    tts_root = paths.tts_path()
    if not tts_root:
        log("Pack TTS (XTTS) absent pour ce short — abandon TTS local")
        return False
    venv_python = os.path.join(tts_root, "venv", "Scripts", "python.exe")

    script = f"""
import sys
sys.path.insert(0, r"{tts_root}")
from tts_total import initialiser_projet, generer_long_texte
import shutil, os

initialiser_projet("short_gen")
resultat = generer_long_texte(
    texte={repr(texte)},
    moteur="{moteur}",
    voice_key="{voix}",
    nom_fichier="{nom_fichier}"
)
if resultat and os.path.exists(resultat):
    shutil.copy(resultat, r"{output_wav}")
    print("OK:" + resultat)
else:
    print("ECHEC")
"""
    script_path = output_wav.replace(".wav", "_gen.py")
    with open(script_path, "w", encoding="utf-8") as f:
        f.write(script)

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"

    try:
        subprocess.run([venv_python, script_path], cwd=tts_root,
                       capture_output=False, env=env)
    except Exception:
        pass
    finally:
        if os.path.exists(script_path):
            os.remove(script_path)

    if str(moteur).lower() not in {"huggingface", "hf"}:
        try:
            from modules.tts.run_tts import _publish_tts_runtime
            _publish_tts_runtime(output_wav, moteur, voix, "completed", f"Dernier Short terminé avec {moteur}.")
        except Exception:
            pass

    return os.path.exists(output_wav)


def generer_audio_short(texte, output_wav, langue, voix_choix="3", hf_voice_route=None,
                        hf_wait_for_network=False):
    """Genere l'audio d'un short avec la voix choisie.
    Si la voix demandee échoue, le créole F5 échoue explicitement :
    il n'est jamais remplacé par une voix française ou anglaise.
    Le fallback est journalisé clairement."""
    cfg = VOIX_MAP_SHORTS.get(voix_choix, VOIX_MAP_SHORTS["3"])
    moteur = cfg["moteur"]
    voix = cfg["voix"]
    # Métadonnée consommée par l'Édition pour documenter un fallback au lieu
    # de faire croire que la voix cloud initiale a produit le fichier.
    generer_audio_short.last_result = {
        "engine": moteur, "voice_key": voix, "fallback": False, "reason": ""
    }

    if _run_tts_script(texte, output_wav, moteur, voix, hf_voice_route=hf_voice_route,
                       hf_wait_for_network=hf_wait_for_network):
        return True

    primary_error = str(getattr(_run_tts_script, "last_error", "") or "").strip()
    # Le moteur HF signale ce marqueur quand le quota ZeroGPU est épuisé ou
    # que le Space public est temporairement indisponible. Les Shorts doivent
    # suivre le même secours local XTTS que les chapitres de vidéos longues.
    # Le secours est limité à cette panne de capacité/réseau, pas aux erreurs
    # de configuration permanentes (clé invalide, requête refusée, etc.).
    error_key = primary_error.casefold()
    hf_capacity_exhausted = (
        "xtts_fallback_required" in error_key
        or any(marker in error_key for marker in (
            "zerogpu", "zero gpu", "quota", "rate limit", "too many requests",
            "insufficient credit", "insufficient funds", "credits exhausted",
            "credit balance", "out of credits", "billing limit", "payment required",
            "resource exhausted", "usage limit",
        ))
        or bool(re.search(r"\b(?:402|429)\b", error_key))
    )
    if (moteur in {"huggingface", "hf"} and hf_capacity_exhausted):
        try:
            config = paths.lire_config() or {}
            tts_cfg = config.get("tts") or {}
            from modules.tts.voix_config import get_voix_config
            fallback_id = str(tts_cfg.get("hf_xtts_fallback_voice") or "2")
            fallback_profile = get_voix_config(fallback_id)
            if str(fallback_profile.get("moteur") or "").lower() != "xtts":
                fallback_profile = get_voix_config("2")
            fallback_voice = str(fallback_profile.get("voix") or "xtts_clone_vwa_soft")
            fallback_label = str(fallback_profile.get("label") or fallback_voice)
            log(f"Secours local XTTS activé après indisponibilité Hugging Face : {fallback_label}")
            if _run_tts_script(texte, output_wav, "xtts", fallback_voice,
                               nom_fichier="short_audio_xtts_fallback"):
                generer_audio_short.last_result = {
                    "engine": "xtts", "voice_key": fallback_voice,
                    "fallback": True,
                    "reason": f"Hugging Face indisponible ({primary_error}); secours local XTTS : {fallback_label}",
                }
                return True
            fallback_error = str(getattr(_run_tts_script, "last_error", "") or "Pack XTTS absent, incomplet ou génération locale échouée.")
            primary_error = f"{primary_error} | Secours local XTTS échoué ({fallback_label}) : {fallback_error}"
        except Exception as fallback_exc:
            primary_error = f"{primary_error} | Secours local XTTS impossible : {fallback_exc}"

    # Le moteur choisi par l'utilisateur est un contrat. Une substitution
    # silencieuse change la personnalité de toute la vidéo et rend le résultat
    # trompeur. Le pipeline conserve les fichiers déjà valides et signale
    # précisément la voix qui a échoué; l'utilisateur peut ensuite reprendre.
    generer_audio_short.last_result["reason"] = (
        f"Hugging Face : {primary_error}" if primary_error else
        "La voix sélectionnée n’a produit aucun fichier audio. Aucun changement de timbre appliqué."
    )
    print(f"[SHORTS] Echec TTS strict: moteur='{moteur}', voix='{voix}'. Aucun fallback appliqué.")
    return False

def generer_srt_for_short(audio_path, texte, output_srt):
    """Génère des sous-titres courts, une ligne, calés sur la durée audio."""
    duree = get_duree(audio_path)

    # Calculer le temps par mot (en supposant ~130 mots/min)
    mots = texte.split()
    nb_mots = len(mots)
    temps_par_mot = duree / nb_mots if nb_mots > 0 else 1

    def tc(value):
        return f"{int(value//3600):02d}:{int((value%3600)//60):02d}:{int(value%60):02d},{int((value%1)*1000):03d}"

    # Maximum 28 caractères et 5 mots : libass garde une seule ligne en 9:16
    # et ne masque plus l'action qui se déroule au milieu de l'écran.
    groups, start, current = [], 0, []
    for index, mot in enumerate(mots):
        proposal = " ".join(current + [mot])
        if current and (len(proposal) > 28 or len(current) >= 5):
            groups.append((start, index, " ".join(current)))
            start, current = index, [mot]
        else:
            current.append(mot)
    if current:
        groups.append((start, len(mots), " ".join(current)))

    srt_lines = []
    for number, (first, last, bloc) in enumerate(groups, 1):
        debut_bloc = first * temps_par_mot
        fin_bloc = max(debut_bloc + 0.25, last * temps_par_mot - 0.04)
        srt_lines.extend([str(number), f"{tc(debut_bloc)} --> {tc(fin_bloc)}", bloc, ""])

    with open(output_srt, "w", encoding="utf-8") as f:
        f.write("\n".join(srt_lines).strip() + "\n")

    return os.path.exists(output_srt)

def get_duree(path):
    if not os.path.exists(path):
        log(f"  Fichier introuvable pour get_duree: {path}")
        return 60
    result = subprocess.run([FFMPEG, "-i", path], capture_output=True, text=True)
    for line in result.stderr.split("\n"):
        if "Duration" in line:
            t = line.strip().split("Duration:")[1].split(",")[0].strip()
            h, m, s = t.split(":")
            duree = float(h)*3600 + float(m)*60 + float(s)
            return duree
    log(f"  Impossible de lire la duree de {os.path.basename(path)}, fallback 60s")
    return 60

# Effets pour les Shorts (Ken Burns en vertical)
EFFETS_KENBURNS_SHORTS = [
    "zoom_in_centre", "zoom_out_centre",
    "pan_haut_bas", "pan_bas_haut",
]

def get_kenburns_vf_shorts(effet, w, h, duree):
    fps = 25
    frames = int(duree * fps)
    if effet == "zoom_in_centre":
        zp = f"z='min(1+on/{frames}*0.3,1.3)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps}"
    elif effet == "zoom_out_centre":
        zp = f"z='if(lte(on,1),1.3,max(1.0,1.3-on/{frames}*0.3))':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps}"
    elif effet == "pan_haut_bas":
        zp = f"z=1.2:y='on/{frames}*(ih-(ih/zoom))':x='iw/2-(iw/zoom/2)':d={frames}:s={w}x{h}:fps={fps}"
    elif effet == "pan_bas_haut":
        zp = f"z=1.2:y='(ih-(ih/zoom))-on/{frames}*(ih-(ih/zoom))':x='iw/2-(iw/zoom/2)':d={frames}:s={w}x{h}:fps={fps}"
    else:
        zp = f"z=1.2:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps}"
    # 2160 px laisse une marge nette pour le zoom en 1080x1920, sans le coût
    # disproportionné d'une image temporaire 8K (RAM et montage très lents).
    return f"scale=2160:-1,zoompan={zp}"

def choisir_musique(music_path, project_path=None):
    from modules.audio.music_selection import choisir_musique_locale
    selected = choisir_musique_locale(project_path or music_path, music_path)
    return str(selected) if selected else None

def generer_musique_fond_projet(shorts_path, sujet, type_contenu, config):
    """
    Générer automatiquement une musique de fond pour le projet Shorts.

    Priority order:
    1. ComposIA (génération IA) - si disponible
    2. Fallback vers musique existante dans assets/music
    """
    log("  Generation musique de fond...")

    # Déterminer le prompt selon le type de contenu
    if type_contenu == "priere":
        prompt = f"Fais-moi une musique de fond pieuse, très douce et lente pour une prière, avec piano feutré, cordes legato et nappes aériennes. Pas de batterie, pas d'attaques synthétiques, notes espacées et réverbération chaleureuse. Sujet: {sujet}"
        duree = 120
    elif type_contenu == "storytelling":
        prompt = f"Fais-moi une musique cinematique et narrative pour une histoire/narration, sans batterie. Sujet: {sujet}"
        duree = 180
    elif type_contenu == "kids_story":
        prompt = f"Fais-moi une musique instrumentale douce, lumineuse et rassurante pour une histoire originale destinée aux enfants de 5 à 8 ans : piano feutré, célesta légère, nappes chaleureuses et cordes très douces. Sans voix, sans batterie, sans effets brusques, sans tension ni notes agressives. Sujet: {sujet}"
        duree = 120
    else:
        prompt = f"Fais-moi une musique de fond agréable et harmonieuse pour une vidéo. Sujet: {sujet}"
        duree = 120

    # Étape 1: Tenter ComposIA si Ollama est accessible
    try:
        import requests
        ollama_ok = requests.get("http://localhost:11434", timeout=3).status_code == 200
    except:
        ollama_ok = False

    # ComposIA Next est appelé avec ``--sans-ia`` par son connecteur : Ollama
    # améliore éventuellement d'autres étapes, mais son absence ne doit jamais
    # empêcher la composition déterministe locale.
    composia_next_dir = Path(
        os.environ.get("COMPOSIA_NEXT_DIR")
        or config.get("composia_next_path")
        or (Path.home() / "Desktop" / "ComposIA_Next")
    )
    composia_installe = (composia_next_dir / "generate.py").is_file()
    if not ollama_ok and composia_installe:
        log("  Ollama indisponible; ComposeIA Next continue en mode local sans IA")

    if ollama_ok or composia_installe:
        try:
            # Deux minutes de musique multipiste peuvent dépasser 90 s lorsque
            # XTTS/FFmpeg utilisent déjà le CPU. Ne pas tuer une composition
            # saine avant le timeout interne de ComposIA Next.
            timeout_seconds = int(config.get("composia_timeout_shorts", 300) or 300)
            result = _generer_composia_avec_delai(
                shorts_path, prompt, duree, timeout_seconds
            ) or {"succes": False, "error": "timeout ComposIA"}

            if result.get("succes") and result.get("mp3"):
                preparer_audio_pour_video(str(shorts_path), result["mp3"])
                manifest = {
                    "source": result.get("source", "composia"),
                    "fallback": bool(result.get("fallback", False)),
                    "audio": str(result.get("mp3")),
                    "generation_dir": result.get("generation_dir"),
                    "library_path": result.get("library_path"),
                    "generator_error": result.get("generator_error"),
                    "prompt": prompt,
                    "duree_cible_sec": duree,
                    "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                }
                manifest_path = Path(shorts_path) / "audio" / "music_manifest.json"
                temp_manifest = manifest_path.with_suffix(".json.tmp")
                temp_manifest.write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                os.replace(temp_manifest, manifest_path)
                if manifest["fallback"]:
                    log("  ComposIA indisponible; musique réutilisée depuis la bibliothèque")
                    if manifest["generator_error"]:
                        log(f"  Cause ComposeIA: {manifest['generator_error']}")
                else:
                    log(f"  Musique réellement générée par ComposIA: {os.path.basename(result['mp3'])}")
                return result["mp3"]
            if result.get("error"):
                log(f"  ComposIA échoué: {result['error']}")
        except Exception as e:
            log(f"  ComposIA échoué: {e}")

    # Étape 2: Fallback vers musique existante
    log("  Fallback vers musique existante...")
    from modules.audio.music_selection import copier_musique_locale
    dest_path = copier_musique_locale(shorts_path, paths.MUSIC_DIR)
    if dest_path:
        log(f"  Musique locale sélectionnée: {dest_path.name}")
        return str(dest_path)

    log("  Aucune musique disponible")
    return None


def _run_ffmpeg(cmd, timeout=600):
    """Lance ffmpeg avec un timeout : un blocage devient une erreur propre
    (TimeoutExpired) au lieu de geler le pipeline indefiniment."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def ajouter_musique(video_path, music_path, output_path, music_volume=0.05,
                    voice_reverb=0.30, music_tempo=0.96, music_reverb=0.65):
    """Mix Short : voix nette, musique douce et ducking sous la voix.

    Les réglages de réverbération ne touchent que la piste musicale. Le WAV
    de narration reste intact et la voix garde son niveau original.
    """
    try:
        niveau_reverb = max(0.0, min(float(voice_reverb), 1.0))
    except (TypeError, ValueError):
        niveau_reverb = 0.30
    reverb_wet = min(0.12, niveau_reverb * 0.12)
    voice_fx = "highpass=f=70,equalizer=f=180:width_type=o:width=1:g=-1.2,equalizer=f=2800:width_type=o:width=1.2:g=1.2"
    if reverb_wet >= 0.01:
        voice_fx += f",aecho=0.75:0.45:45:{reverb_wet:.3f}"
    try:
        tempo = max(0.90, min(float(music_tempo), 1.0))
    except (TypeError, ValueError):
        tempo = 0.96
    try:
        music_wet = max(0.0, min(float(music_reverb), 1.0)) * 0.30
    except (TypeError, ValueError):
        music_wet = 0.20
    music_fx = (
        f"atempo={tempo:.3f},"
        "equalizer=f=2500:width_type=h:width=1800:g=-4,"
        "equalizer=f=4500:width_type=h:width=2200:g=-3,"
        "lowpass=f=9500,"
        "acompressor=threshold=0.08:ratio=3:attack=20:release=320:makeup=1"
    )
    if music_wet >= 0.01:
        music_fx += f",aecho=0.80:0.70:90:{music_wet:.3f}"
    cmd = [
        FFMPEG, "-y", "-i", video_path,
        "-stream_loop", "-1", "-i", music_path,
        "-filter_complex",
        f"[0:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo,{voice_fx}[voice];"
        f"[1:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo,{music_fx},volume={music_volume}[music];"
        # Ducking modéré : la musique reste audible même lorsque la narration
        # enchaîne plusieurs phrases sans pause, tout en restant sous la voix.
        "[music][voice]sidechaincompress=threshold=0.080:ratio=4:attack=25:release=500[ducked_music];"
        "[voice][ducked_music]amix=inputs=2:duration=first:dropout_transition=3[aout]",
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-shortest", output_path
    ]
    result = _run_ffmpeg(cmd)
    return result.returncode == 0

def lire_video_config(project_path=None):
    # Pour les shorts, on utilise la config globale
    cfg_path = str(paths.chemin_app("config_video.json"))
    if os.path.exists(cfg_path):
        with open(cfg_path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    # Les Shorts suivent également le mouvement doux activé par défaut.
    return {"qualite": "1", "audio_fmt": "1", "zoompan": "2"}

def get_parametres_qualite(qualite_choix, zoompan_choix):
    qualites = {
        "1": {"crf": "28", "preset": "veryfast"},
        "2": {"crf": "23", "preset": "fast"},
        "3": {"crf": "18", "preset": "slow"}
    }
    zoompan_map = {"0": False, "1": True, "2": True}
    q = qualites.get(qualite_choix, qualites["1"])
    # An omitted/invalid setting should not silently produce frozen images.
    # Only an explicit "0" disables the slow Ken Burns movement.
    z = zoompan_map.get(str(zoompan_choix), True)
    return q["crf"], q["preset"], z

def get_combined_audio_filter(config):
    """Retourne le filtre audio FFmpeg combiné (denoiser + gate)"""
    # Importer depuis audio_cleanup pour la version complète
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "audio"))
        from audio_cleanup import get_combined_audio_filter as _cleanup_filter
        return _cleanup_filter(config)
    except ImportError:
        # Fallback : denoiser only
        filters = []
        if config.get("denoiser_enabled", True):
            strength = config.get("denoiser_strength", "medium")
            nf_map = {"light": "-35", "medium": "-25", "strong": "-18"}
            nf = nf_map.get(strength, "-25")
            filters.append(f"highpass=f=80,afftdn=nf={nf}:nt=w")
        if config.get("gate_enabled", True):
            sensitivity = config.get("gate_sensitivity", 0.5)
            attack = config.get("gate_attack", 0.01)
            release = config.get("gate_release", 0.5)
            seuil_base = -15 - (sensitivity * 5)
            filters.append(f"agate=threshold={seuil_base:.0f}dB:attack={attack}:release={release}:makeup=1.0")
            filters.append("silenceremove=start_periods=1:start_threshold=-45dB:stop_periods=1:stop_threshold=-45dB:start_silence=0.5:stop_silence=1.0")
        return ",".join(filters) if filters else None

def _creer_piste_visuelle_multi_images(media_paths, output_path, duree):
    """Monte plusieurs illustrations verticales avec mouvements et fondus.

    Les scènes sont générées avant les sous-titres : ceux-ci restent donc
    parfaitement lisibles pendant les transitions. Le fichier produit vit dans
    le dossier de travail et est supprimé juste après l'export final.
    """
    images = [str(Path(item)) for item in media_paths if Path(item).is_file()]
    if len(images) < 2:
        return None
    W, H, fps = 1080, 1920, 25
    transition = min(0.65, max(0.35, float(duree) / 80.0))
    scene_duration = (float(duree) + transition * (len(images) - 1)) / len(images)
    frames = max(2, int(scene_duration * fps))
    work_dir = Path(output_path).parent / ".render_work"
    work_dir.mkdir(parents=True, exist_ok=True)
    visual_path = work_dir / f"{Path(output_path).stem}_visual.mp4"
    command = [FFMPEG, "-y"]
    for image in images:
        command.extend(["-loop", "1", "-framerate", str(fps), "-t", f"{scene_duration:.3f}", "-i", image])

    filters = []
    for index in range(len(images)):
        effect = EFFETS_KENBURNS_SHORTS[index % len(EFFETS_KENBURNS_SHORTS)]
        if effect == "zoom_in_centre":
            zoom = f"z='min(1+on/{frames}*0.22,1.22)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        elif effect == "zoom_out_centre":
            zoom = f"z='if(lte(on,1),1.22,max(1.0,1.22-on/{frames}*0.22))':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        elif effect == "pan_haut_bas":
            zoom = f"z=1.14:x='iw/2-(iw/zoom/2)':y='on/{frames}*(ih-(ih/zoom))'"
        else:
            zoom = f"z=1.14:x='iw/2-(iw/zoom/2)':y='(ih-(ih/zoom))-on/{frames}*(ih-(ih/zoom))'"
        # Colorimétrie cinématique + grain très léger. Le mouvement principal
        # reste le Ken Burns, afin de ne pas donner un rendu agressif.
        filters.append(
            f"[{index}:v]scale=2160:-1,zoompan={zoom}:d={frames}:s={W}x{H}:fps={fps},"
            f"eq=contrast=1.045:saturation=1.06,noise=alls=1.2:allf=t+u,vignette=PI/5,format=yuv420p[v{index}]"
        )
    previous = "v0"
    for index in range(1, len(images)):
        offset = index * (scene_duration - transition)
        target = f"x{index}"
        transition_name = ("fade", "fadeblack", "dissolve", "wipeleft")[index % 4]
        filters.append(
            f"[{previous}][v{index}]xfade=transition={transition_name}:duration={transition:.3f}:offset={offset:.3f}[{target}]"
        )
        previous = target
    command.extend([
        "-filter_complex", ";".join(filters), "-map", f"[{previous}]",
        "-t", f"{float(duree):.3f}", "-r", str(fps), "-an",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(visual_path),
    ])
    result = _run_ffmpeg(command, timeout=900)
    if result.returncode != 0 or not visual_path.is_file() or visual_path.stat().st_size <= 1024:
        visual_path.unlink(missing_ok=True)
        return None
    return str(visual_path)


def creer_video_short(audio_path, media_path, output_path, titre, config, shorts_path=None, use_zoompan=False, langue="fr", duree_sec=60, type_contenu="priere"):
    # Preset automatique : ce choix ne dépend pas d'un clic dans l'interface.
    # Il harmonise immédiatement sous-titres, espaces sûrs et finition pro.
    from modules.video.hyperframes_adapter import apply_ffmpeg_preset, render_finish
    config, visual_preset = apply_ffmpeg_preset(
        config, {"type_contenu": type_contenu, "sujet": titre, "titre": titre, "short": True}, is_short=True
    )
    duree = get_duree(audio_path)
    log(f"  Duree audio detectee: {duree:.1f}s (cible: {duree_sec}s)")

    # Validation : si l'audio est bien plus court que la cible, avertir
    if duree > 0 and duree < duree_sec * 0.3:
        log(f"  ⚠ ATTENTION: l'audio ne fait que {duree:.0f}s au lieu de {duree_sec}s cibles")
        log(f"  Le TTS semble avoir genere un fichier trop court")
    elif duree < 1:
        log(f"  ⚠ Audio extremement court ({duree:.2f}s) - fichier peut-etre corrompu")
    elif duree > float(duree_sec) + 2.0:
        # Une marge de 2 s absorbe les silences TTS; au-delà le script doit
        # réellement être raccourci.
        raise ValueError(f"Audio Short trop long ({duree:.1f}s > {duree_sec}s) — régénération requise")

    # Format vertical 9:16 pour Shorts
    W, H = 1080, 1920

    qualite_cfg = lire_video_config()
    crf, preset, use_zoompan = get_parametres_qualite(
        qualite_cfg.get("qualite", "1"),
        qualite_cfg.get("zoompan", "2")
    )

    # Texte titre adapte
    titre_court = titre[:40] + "..." if len(titre) > 40 else titre

    media_paths = list(media_path) if isinstance(media_path, (list, tuple)) else [media_path]
    media_paths = [str(item) for item in media_paths if item]
    if not media_paths:
        raise ValueError("Aucun visuel fourni pour le Short")
    generated_visual = None
    # Plusieurs images deviennent une vraie séquence vivante. Les vidéos
    # téléchargées restent un clip unique, car elles possèdent déjà du mouvement.
    if len(media_paths) > 1 and all(Path(item).suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm"} for item in media_paths):
        generated_visual = _creer_piste_visuelle_multi_images(media_paths, output_path, duree)
        if generated_visual:
            media_paths = [generated_visual]
            log(f"  Séquence visuelle : {len(media_path)} scènes avec fondus")
    media_path = media_paths[0]
    is_video = Path(media_path).suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}

    # Effet Ken Burns réservé aux images ; une vidéo conserve son mouvement.
    if use_zoompan and not is_video:
        kb_effet = random.choice(EFFETS_KENBURNS_SHORTS)
        kb_vf = get_kenburns_vf_shorts(kb_effet, W, H, duree)
        vf = f"{kb_vf},scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,format=yuv420p"
    else:
        vf = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},format=yuv420p"

    # Recherche du fichier SRT associe
    srt_path = audio_path.replace(".wav", ".srt")
    srt_used = None
    if os.path.exists(srt_path):
        srt_used = srt_path
    else:
        # Chercher dans le dossier audio
        audio_dir = os.path.dirname(audio_path)
        srt_files = list(Path(audio_dir).glob("short_*.srt"))
        if srt_files:
            srt_used = str(srt_files[0])

    # Ajouter les sous-titres SRT si disponibles
    if srt_used:
        srt_escaped = srt_used.replace("\\", "/").replace("C:", "C\\:")
        # Sous-titres courts, en bas dans une capsule sombre douce : visibles
        # sans cacher le personnage ni le centre de l'image.
        vf += f",subtitles='{srt_escaped}':force_style='FontName=Arial,FontSize=22,Bold=-1,PrimaryColour=&H00FFF7E7&,OutlineColour=&H8C090B15&,BackColour=&H96090B15&,Outline=7,Shadow=0,Alignment=2,MarginV=210,BorderStyle=3'"
        log(f"  SRT ajoute: {os.path.basename(srt_used)}")

    # Rechercher la musique de fond générée par ComposIA
    music_file = None
    if shorts_path:
        audio_dir = Path(shorts_path) / "audio"
        musique_composia = audio_dir / "musique_fond.mp3"
        if musique_composia.exists():
            music_file = str(musique_composia)
            log(f"  Musique de fond: {musique_composia.name}")
        else:
            # Fallback vers musique_path dans config
            music_file = choisir_musique(str(paths.MUSIC_DIR))

    # Constructeur de commande FFmpeg
    cmd = [
        FFMPEG, "-y",
        *( ["-stream_loop", "-1"] if is_video else ["-loop", "1"] ),
        "-i", media_path,
        "-i", audio_path,
        "-map", "0:v:0", "-map", "1:a:0",
        "-vf", vf,
        "-c:v", "libx264", "-preset", preset, "-crf", crf,
        "-r", "25", "-t", str(duree),
        "-c:a", "aac", "-b:a", "192k",
        "-shortest", "-movflags", "+faststart",
    ]

    # PAS de denoiser/gate pour les shorts : trop agressif, coupe l'audio
    # Les shorts sont courts, le TTS produit déjà un audio propre
    cmd.append(output_path)

    # Montage de base. Timeout genereux (900s) : sur CPU lent, un encodage
    # 1080x1920 depasse facilement 180s sous charge (constate en validation :
    # short saute avec mp4 partiel "moov atom not found"). On supprime le
    # fichier partiel pour ne pas laisser une video corrompue dans le projet.
    try:
        result = _run_ffmpeg(cmd, timeout=900)
    except subprocess.TimeoutExpired:
        log("  Video: montage ffmpeg > 15 min — short abandonne (fichier partiel supprime)")
        try:
            os.remove(output_path)
        except OSError:
            pass
        raise
    finally:
        # La piste de scènes ne sert qu'à assembler le master final.
        if generated_visual:
            Path(generated_visual).unlink(missing_ok=True)

    # Ajouter musique de fond apres la video de base.
    # La musique est un BONUS : un echec (timeout, fichier indecodable) ne doit
    # pas faire perdre la video. Si la passe musique a ecrase output_path avec
    # un fichier partiel, on restaure la video de base (sans musique).
    if music_file and result.returncode == 0:
        video_intermediaire = output_path.replace(".mp4", "_temp.mp4")
        try:
            shutil.copy(output_path, video_intermediaire)
            ok_m = ajouter_musique(video_intermediaire, music_file, output_path,
                                   config.get("music_volume", 0.05),
                                   config.get("reverb_level", 0.30),
                                   config.get("music_tempo", 0.96),
                                   config.get("music_reverb", 0.65))
        except Exception as e:
            log(f"  Note: musique non ajoutee ({e}) — video de base conservee")
            ok_m = False
            try:
                shutil.copy(video_intermediaire, output_path)  # restaure la video sans musique
            except OSError:
                pass
        if ok_m:
            os.remove(video_intermediaire)
        else:
            # Si echec musique, garder la video sans musique
            log(f"  Note: musique non ajoutee (video conservee)")

    ok = result.returncode == 0 and os.path.isfile(output_path) and os.path.getsize(output_path) > 1024
    if ok:
        # Finition HyperFrames facultative. Le Short FFmpeg est déjà complet;
        # si le navigateur de rendu échoue, il reste donc publiable.
        try:
            hf_config = {**config, "video_resolution": "1080x1920"}
            hf = render_finish(
                output_path, shorts_path or Path(output_path).parent,
                {"type_contenu": type_contenu, "sujet": titre, "titre": titre, "short": True},
                duration_seconds=duree,
                config=hf_config,
                log=lambda message: log(f"  {message}"),
            )
            Path(output_path).with_suffix(".hyperframes.json").write_text(
                json.dumps(hf, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if hf.get("status") == "rendered":
                log(f"  HyperFrames applique: {hf.get('preset')}")
            elif hf.get("status") == "fallback":
                log("  HyperFrames indisponible: rendu FFmpeg professionnel conserve")
        except Exception as exc:
            log(f"  Note HyperFrames non bloquante: {exc}")
    return ok

def choisir_image(assets_path, sujet, langue):
    bg_dir = Path(assets_path) / "backgrounds"
    # Les exemples et packs éditoriaux peuvent déposer une illustration
    # explicitement liée au sujet. Elle prime sur le choix aléatoire général,
    # afin de préserver la cohérence personnage / narration.
    normalized_subject = re.sub(r"[^a-z0-9]+", "_", (sujet or "").lower())
    subject_assets = list(bg_dir.glob(f"kids_{normalized_subject[:28]}*"))
    if subject_assets:
        return str(random.choice(subject_assets))
    images = list(bg_dir.glob("*.jpg")) + list(bg_dir.glob("*.png"))
    if images:
        return str(random.choice(images))
    # Repli : dossier backgrounds/ vide (gitignoré, absent en mode source).
    # Générer un fond de secours pour que les shorts produisent quand même une
    # vidéo au lieu d'être sautés silencieusement (« Aucun short genere »).
    return _image_fond_secours(assets_path)


def _image_huggingface_short(sujet, langue, project_root=None, variation=0):
    """Génère un visuel vertical lié au Short, sans passer par Pexels.

    Le résultat est conservé dans le projet afin qu'une reprise ne consomme
    pas une seconde requête Hugging Face. Cette fonction est volontairement
    appelée uniquement pour le mode explicite ``hf_images``.
    """
    try:
        import hashlib

        root = Path(project_root) if project_root else (paths.PROJECTS_DIR / "generated_hf_images")
        destination_dir = root / "images" / "huggingface"
        destination_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(f"{langue}|{variation}|{sujet}".encode("utf-8")).hexdigest()[:16]
        destination = destination_dir / f"hf_{digest}.png"
        if destination.is_file() and destination.stat().st_size > 1024:
            try:
                from modules.images.visual_library import keywords_for, register_image
                register_image(destination, keywords=keywords_for(sujet), provider="huggingface",
                               project_id=root.name, scene=variation)
            except Exception:
                pass
            return str(destination)

        language_label = "French" if langue == "fr" else "English"
        scene_hints = (
            "Opening establishing scene: show the place, atmosphere and emotional starting point.",
            "First narrative scene: show a meaningful detail or action from the beginning of the story.",
            "Turning-point scene: show the central emotion or important change in the narration.",
            "Reflection scene: show a calm, symbolic visual related to the words being spoken.",
            "Closing scene: show a peaceful, hopeful resolution that completes the narration.",
        )
        scene_hint = scene_hints[int(variation) % len(scene_hints)]
        from modules.images.visual_directions import visual_direction
        direction = visual_direction(sujet, variation)
        prompt = (
            f"Vertical {direction['look']} for a {language_label} short video about: {sujet}. "
            f"{scene_hint} Create a distinct scene from the other illustrations. "
            f"Use this distinct color palette: {direction['palette']}. "
            f"Use this composition: {direction['composition']}. "
            "The image must clearly illustrate the subject, be calm, dark and soothing, "
            "with natural skin and material textures, realistic light, no text, no logo, no watermark. "
            "Never show sexualized people, revealing clothing, saints, angels, religious statues, "
            "or religious icons. Portrait 9:16 composition."
        )
        from modules.hf_direct import get_hf_api
        image_bytes = get_hf_api().generate_image(prompt, width=768, height=1344)
        temporary = destination.with_suffix(".tmp")
        temporary.write_bytes(image_bytes)
        temporary.replace(destination)
        # La copie de bibliothèque est indexée indépendamment du projet. Ainsi,
        # un projet peut être archivé sans faire perdre les visuels au mode local.
        try:
            from modules.images.visual_library import keywords_for, register_image
            register_image(destination, keywords=keywords_for(f"{sujet} {scene_hint}"),
                           provider="huggingface", prompt=prompt,
                           project_id=root.name, scene=variation)
        except Exception as library_exc:
            log(f"  Index visuel non bloquant : {library_exc}")
        log(f"  Image Hugging Face générée : {destination.name}")
        return str(destination)
    except Exception as exc:
        log(f"  Image Hugging Face indisponible : {exc}")
        return None


def choisir_medias_short(sujet, langue, mode_visuel="mix", project_id=None, count=5):
    """Retourne plusieurs visuels cohérents pour raconter un Short.

    En mode images Hugging Face, cinq scènes différentes sont demandées afin
    qu'un Short ne soit jamais une image figée pendant toute sa durée. Pour
    les médias locaux, la fonction privilégie également des fichiers distincts
    sans multiplier les téléchargements réseau.
    """
    # Une minute = environ cinq respirations visuelles de 10-14 secondes.
    # Le maximum protège le CPU et le quota distant sur les formats très longs.
    count = max(1, min(int(count or 5), 5))
    mode = mode_visuel if mode_visuel in {"images", "videos", "mix", "hf_images", "local_images"} else "mix"
    if mode == "local_images":
        # Mode sans réseau : réutilise les visuels déjà indexés par mots-clés.
        # Il ne déclenche ni Space public ni fournisseur payant.
        try:
            from modules.images.visual_library import find_images
            visuals = find_images(sujet, limit=count)
            if visuals:
                log(f"  Bibliothèque locale : {len(visuals)} visuel(s) trouvé(s) pour ce sujet")
                return visuals
        except Exception as exc:
            log(f"  Bibliothèque locale indisponible : {exc}")
        fallback = choisir_image(str(paths.ASSETS_DIR), sujet, langue)
        return [fallback] if fallback else []
    if mode == "hf_images":
        visuals = []
        for variation in range(count):
            image = _image_huggingface_short(sujet, langue, project_id, variation=variation)
            if image and image not in visuals:
                visuals.append(image)
        if visuals:
            return visuals
        # Le mode HF est une demande explicite. Ne pas le présenter comme
        # réussi en réutilisant silencieusement un fond local générique.
        log("  Aucun visuel HF généré; pas de remplacement silencieux par un fond réutilisé.")
        return []

    # Les clips vidéo ont déjà leur propre mouvement. Un seul clip est plus
    # fluide qu'une succession de vidéos téléchargées au hasard.
    if mode == "videos":
        media = choisir_media_short(sujet, langue, mode, project_id)
        return [media] if media else []

    visuals = []
    for _ in range(count):
        media = choisir_media_short(sujet, langue, "images" if mode == "images" else mode, project_id)
        if media and media not in visuals:
            visuals.append(media)
    if not visuals:
        media = choisir_media_short(sujet, langue, mode, project_id)
        if media:
            visuals.append(media)
    return visuals


def choisir_media_short(sujet, langue, mode_visuel="mix", project_id=None):
    """Retourne un média local adapté au mode demandé pour un Short.

    En mode ``videos``, aucun repli image n'est permis : l'utilisateur a
    explicitement demandé un clip animé. En mode mix, une indisponibilité de
    clip reste récupérable par une image statique.
    """
    mode = mode_visuel if mode_visuel in {"images", "videos", "mix", "hf_images", "local_images"} else "mix"
    if mode == "local_images":
        try:
            from modules.images.visual_library import find_images
            matches = find_images(sujet, limit=1)
            if matches:
                return matches[0]
        except Exception:
            pass
        return choisir_image(str(paths.ASSETS_DIR), sujet, langue)
    if mode == "hf_images":
        generated = _image_huggingface_short(sujet, langue, project_id)
        # Un échec HF ne doit jamais rediriger silencieusement vers Pexels :
        # le choix utilisateur reste "images générées". Seul un fond local
        # sûr permet au pipeline de terminer.
        return generated or choisir_image(str(paths.ASSETS_DIR), sujet, langue)
    if mode == "images" or (mode == "mix" and random.random() < 0.5):
        return choisir_image(str(paths.ASSETS_DIR), sujet, langue)
    try:
        from services.media.media_library import preparer_medias
        if langue == 'en' and (' AI ' in (' ' + sujet.upper() + ' ') or 'ARTIFICIAL INTELLIGENCE' in sujet.upper()):
            from services.media.downloader import telecharger_pexels
            import hashlib
            query = 'artificial intelligence technology'
            if 'DOCTOR' in sujet.upper():
                query = 'medical technology doctor'
            elif 'ALIEN' in sujet.upper():
                query = 'space telescope stars'
            elif 'INTERNET' in sujet.upper():
                query = 'computer network server'
            dest = paths.ASSETS_DIR / 'videos' / 'technology' / (hashlib.sha256(sujet.encode()).hexdigest()[:20] + '.mp4')
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.is_file() or telecharger_pexels(query, str(dest), orientation='portrait'):
                return str(dest)
        medias = preparer_medias(sujet, 60, mode_visuel="videos", langue=langue, projet_id=project_id)
        clips = medias.get("videos") or []
        if clips:
            clip = clips[0].get("chemin") if isinstance(clips[0], dict) else clips[0]
            if clip and Path(clip).is_file():
                return str(clip)
    except Exception as e:
        log(f"  Média animé indisponible: {e}")
    return None if mode == "videos" else choisir_image(str(paths.ASSETS_DIR), sujet, langue)


def _image_fond_secours(assets_path):
    try:
        from PIL import Image, ImageDraw
        dest_dir = Path(assets_path) / "backgrounds"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / "_fallback_fond.png"
        if not dest.exists():
            W, H = 1080, 1920
            img = Image.new("RGB", (W, H))
            draw = ImageDraw.Draw(img)
            for y in range(H):
                r = int(18 + 26 * y / H)
                g = int(10 + 18 * y / H)
                b = int(45 + 50 * y / H)
                draw.line([(0, y), (W, y)], fill=(r, g, b))
            img.save(dest, "PNG")
        return str(dest)
    except Exception:
        return None

def generer_thumbnail_short(titre, output_path, content_type="short",
                             sujet=None, langue="fr", type_contenu="priere",
                             style_key="14"):
    """
    Genere une vignette de Short via le generateur UNIFIE
    (modules.thumbnail.unified_thumbnail).

    Le générateur unifié écrit dans project_path/thumbnail/ (PNG + paquet
    PhotoCraft + JSONs)
    ; on copie ensuite le PNG vers output_path (retrocompatibilite shorts
    qui stockait par-short dans thumbnails/short_XX.png).

    Args:
        titre: texte titre affiche sur la vignette
        output_path: chemin cible du PNG (ex: thumbnails/short_01.png)
        content_type: "short" (9:16) par defaut
        sujet: sujet central (sinon = titre)
        langue: "fr" | "en"
        type_contenu: "priere" | "storytelling" | "general"
        style_key: cle de style 1-14

    Returns:
        bool: True si le PNG a ete produit
    """
    try:
        from modules.thumbnail.unified_thumbnail import creer_thumbnail
        from pathlib import Path
        import shutil

        output_path = Path(output_path)

        # Resoudre le dossier projet (racine) a partir du chemin de sortie.
        # Si output est dans .../thumbnails/short_XX.png -> remonter a la racine
        # du projet. Sinon on utilise le dossier parent comme projet.
        parent = output_path.parent
        if parent.name == "thumbnails":
            project_path = parent.parent
        else:
            project_path = parent

        data = {
            "sujet": sujet or titre,
            "titre_video": str(titre or "").strip(),
            "langue": langue,
            "type_contenu": type_contenu,
        }
        res = creer_thumbnail(Path(project_path), data,
                              content_type=content_type, style_key=style_key)

        # Copier le PNG unifie vers le chemin de sortie demande
        if res.get("png") and Path(res["png"]).exists():
            output_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(str(res["png"]), str(output_path))
            # Chaque Short reçoit son propre paquet PhotoCraft ; le paquet de
            # la racine est réécrit à chaque short par le générateur unifié.
            source_pack = Path(project_path) / "thumbnail" / "photocraft"
            target_pack = output_path.parent / f"{output_path.stem}.photocraft"
            if source_pack.is_dir():
                shutil.copytree(source_pack, target_pack, dirs_exist_ok=True)
            if res.get("meta_json") and Path(res["meta_json"]).exists():
                shutil.copy(str(res["meta_json"]), str(output_path.with_suffix(".meta.json")))
            return True
        return False
    except Exception as e:
        log(f"Thumbnail erreur : {e}")
        return False

def main():
    config = lire_json(str(paths.config_path()))

    # Detecter si on reprend un projet existant (chemin passe en argument)
    project_path = sys.argv[1] if len(sys.argv) > 1 else None
    if project_path and os.path.isdir(project_path):
        planjson = os.path.join(project_path, "plan.json")
        if os.path.exists(planjson):
            # Reprendre un projet existant
            plan = lire_json(planjson)
            sujet = plan.get("sujet", "")
            langue = plan.get("langue", "fr")
            type_contenu = plan.get("type_contenu", "priere")
            duree_sec = plan.get("duree_sec", 60)
            nb_shorts = plan.get("nb_shorts", 5)
            voix_choix = None  # A definir selon config

            print("\n  ================================")
            print("  REPRENDRE PROJET SHORTS")
            print("  ================================")
            print(f"  Sujet    : {sujet}")
            print(f"  Langue   : {langue}")
            print(f"  Type     : {type_contenu}")
            print(f"  Duree    : {duree_sec}s")
            print(f"  Nb Shorts: {nb_shorts}")
            print("  ================================")

            # Utiliser le dossier existant
            shorts_path = Path(project_path)
            # Recuperer les titres du plan
            titres = plan.get("titres", [])
            if not titres:
                log("Aucun titre trouve dans le plan. Arret.")
                sys.exit(1)
            nb_shorts = len(titres)
            log(f"Reprise du projet : {shorts_path}")
            log(f"Reprise avec {nb_shorts} Shorts")
        else:
            # Nouveau projet avec sujet en argument
            sujet = sys.argv[1] if len(sys.argv) > 1 else ""
            if not sujet:
                sujet = input("\n  Sujet central des Shorts : ").strip()
                if not sujet: return
    else:
        # Mode interactif normal
        print("\n  ================================")
        print("  GENERATEUR YOUTUBE SHORTS")
        print("  ================================")

        sujet = input("\n  Sujet central des Shorts : ").strip()
        if not sujet: return

        print("\n  Type de contenu :")
        print("  [1] Priere chretienne (FR)")
        print("  [2] Storytelling (FR)")
        print("  [3] Storytelling (EN)")
        print("  [4] General (FR)")
        type_choix = input("  Choix [1] : ").strip() or "1"

        langue = "fr"
        type_contenu = "priere"
        if type_choix == "2": langue, type_contenu = "fr", "storytelling"
        elif type_choix == "3": langue, type_contenu = "en", "storytelling"
        elif type_choix == "4": langue, type_contenu = "fr", "general"

        print("\n  Duree de chaque Short :")
        print("  [1] 30 secondes")
        print("  [2] 60 secondes (1 minute)")
        print("  [3] 90 secondes")
        duree_choix = input("  Choix [2] : ").strip() or "2"
        duree_sec = {"1": 30, "2": 60, "3": 90}.get(duree_choix, 60)

        nb = input("\n  Nombre de Shorts a generer [5] : ").strip() or "5"
        nb_shorts = int(nb) if nb.isdigit() else 5

        print("\n  Voix TTS :")
        print("  [3] Edge Henri (FR)  [4] Edge Denise (FR)")
        print("  [8] Edge Steffan (EN) [9] Edge Ryan (EN)")
        voix_choix = input("  Choix [3] : ").strip() or "3"

        # Dossier projet Shorts
        import re, time
        nom_safe = re.sub(r'[^a-z0-9_]', '_', sujet.lower())[:25]
        shorts_id   = f"shorts_{nom_safe}_{int(time.time())}"
        shorts_path = Path(config["projects_path"]) / shorts_id
        shorts_path.mkdir(parents=True, exist_ok=True)
        (shorts_path / "scripts").mkdir(exist_ok=True)
        (shorts_path / "audio").mkdir(exist_ok=True)
        (shorts_path / "export" / "shorts").mkdir(parents=True, exist_ok=True)
        (shorts_path / "thumbnails").mkdir(exist_ok=True)
        # Generer plan pour nouveau projet
        log(f"Projet Shorts : {shorts_id}")
        log(f"Nombre : {nb_shorts} Shorts de {duree_sec}s")
        log("Generation des titres...")
        titres = generer_plan_shorts(sujet, nb_shorts, type_contenu, langue)
        log(f"{len(titres)} titres generes")
        # Sauvegarder plan
        plan = {
            "id": shorts_id, "sujet": sujet,
            "langue": langue, "type_contenu": type_contenu,
            "duree_sec": duree_sec, "nb_shorts": nb_shorts,
            "titres": titres, "statut": "en_cours"
        }
        ecrire_json(str(shorts_path / "plan.json"), plan)

        # Générer automatiquement la musique de fond avec ComposIA
        log("\n  Generation musique de fond...")
        musique_path = generer_musique_fond_projet(shorts_path, sujet, type_contenu, config)
        if musique_path:
            log(f"  Musique de fond prête: {os.path.basename(musique_path)}")
        else:
            log(f"  Note: musique de fond non disponible")

    succes = 0
    for i, titre in enumerate(titres, 1):
        log(f"\nShort {i}/{nb_shorts} : {titre}")

        # Chemins
        nom_safe_titre = re.sub(r'[^a-z0-9_]', '_', titre.lower())[:30]
        script_path_f  = str(shorts_path / "scripts" / f"short_{i:02d}.txt")
        audio_path     = str(shorts_path / "audio"   / f"short_{i:02d}.wav")
        video_path     = str(shorts_path / "export" / "shorts" / f"short_{i:02d}_{nom_safe_titre}.mp4")
        thumb_path     = str(shorts_path / "thumbnails" / f"short_{i:02d}.png")

        # 1. Script
        log("  Generation script...")
        script = generer_script_short(titre, sujet, type_contenu, langue, duree_sec)
        # Nettoyage des intros IA residuelles
        script = nettoyer_intro_ia(script)
        with open(script_path_f, "w", encoding="utf-8") as f:
            f.write(script)
        log(f"  Script : {len(script.split())} mots")

        # 2. Audio
        log("  Generation audio...")
        ok_audio = generer_audio_short(script, audio_path, langue, voix_choix)
        if not ok_audio:
            log(f"  ECHEC audio — on saute")
            continue

        # 2b. Generation SRT
        srt_path = audio_path.replace(".wav", ".srt")
        generer_srt_for_short(audio_path, script, srt_path)
        log(f"  SRT genere")

        # 3. Plusieurs scènes pour un Short vivant, y compris en mode CLI.
        images = choisir_medias_short(f"{titre}. {script[:420]}", langue, "hf_images", shorts_path)
        if not images:
            log("  Aucun visuel disponible")
            continue

        # 4. Video (avec musique, parametres de qualite et sous-titres)
        log("  Creation video Short...")
        ok_video = creer_video_short(audio_path, images, video_path, titre, config, shorts_path=str(shorts_path), langue=langue, duree_sec=duree_sec, type_contenu=type_contenu)
        if not ok_video:
            log("  ECHEC video")
            continue

        # 5. Thumbnail
        generer_thumbnail_short(titre, thumb_path)

        log(f"  Short {i} OK : {os.path.basename(video_path)}")
        succes += 1

        # Générer projet Shotcut pour chaque short
        log("  Generation projet Shotcut...")
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "gen_shotcut",
                os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "video", "gen_shotcut.py")
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            # Créer un projet Shotcut pour ce short
            short_export_dir = str(shorts_path / "export")
            mod.generer_mlt_for_short(str(shorts_path), i, titre, audio_path, images[0], video_path, config)
        except Exception as e:
            log(f"  Shotcut non genere: {e}")

    # Rapport final
    print(f"\n  ================================")
    print(f"  SHORTS TERMINES !")
    print(f"  {succes}/{nb_shorts} Shorts generes")
    print(f"  Dossier : {shorts_path / 'export' / 'shorts'}")
    print(f"  ================================")

    # Ouvrir dossier
    ouvrir = input("\n  Ouvrir le dossier export ? (o/n) : ").strip()
    if ouvrir == "o":
        subprocess.Popen(["explorer.exe", str(shorts_path / "export")])

if __name__ == "__main__":
    main()
