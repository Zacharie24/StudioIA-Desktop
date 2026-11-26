# -*- coding: utf-8 -*-
"""
content_guard.py — Content Intent Guard.

PRAYER MODE = IMMERSION DANS LA PRIÈRE.
Toute sortie du cadre (contenu méta, référence à la génération, à l'IA, à la
vidéo, à la chaîne, à la série, à l'audience, description du produit, appel à
l'action...) doit être DÉTECTÉE, CORRIGÉE ou REJETÉE avant le TTS.

Pipeline de validation (spec) :
    GENERATION -> CONTENT INTENT CHECK -> META CHECK -> AUDIENCE CHECK
    -> PRAYER PURITY CHECK -> REWRITE IF NECESSARY -> CONTENT CHECK AGAIN
    -> GRAMMAR CHECK -> NATURALNESS CHECK -> FINAL VALIDATION -> TTS

Détection DÉTERMINISTE par catégorie (rapide, hors-ligne), complétée par une
VALIDATION LLM FINALE unique sur la prière assemblée (note prayer_purity).
La réécriture supprime la STRUCTURE méta (pas seulement les mots) et reste
BORNÉE (MAX_CONTENT_REWRITE_ATTEMPTS) — pas de boucle infinie.
Faux positifs : les phrases « vie réelle » (ex. « Seigneur, tu connais les
vidéos que je regarde ») sont signalées au critic, jamais supprimées.

Log au format spec :
    [CONTENT-GUARD] Status: REJECTED / Category: VIDEO_REFERENCE /
    Confidence: 0.90 / Reason: "dans cette vidéo" / Action: rewrite

Auto-test :  python -m modules.prayer.content_guard --self-test
"""

import re
import sys
from pathlib import Path

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(_rac))
    from core import paths


# ---------------------------------------------------------------------------
# 14 catégories sémantiques — patterns (confiance, regex) FR / EN
# ---------------------------------------------------------------------------
# Chaque règle porte une confiance (0..1). Le seuil bloquant est 0.7.
# Les règle en dessous sont signalées (flag critic), jamais bloquantes.

_CATEGORIES_FR = {
    "META_GENERATION": [
        (0.95, r"g[eé]n[eé]r[eé](?:e|es|ée)? (?:automatiquement|par (?:une )?(?:intelligence artificielle|ia))"),
        (0.90, r"(?:produite?|cr[eé]e?|fabriquée?|fabriquee) (?:automatiquement|par (?:une )?ia|par un logiciel)"),
        (0.85, r"cr[eé]e? automatiquement"),
        (0.80, r"automatisation"),
        (0.80, r"automatisée?|automatisee"),
    ],
    "AI_REFERENCE": [
        (0.95, r"intelligence artificielle"),
        (0.90, r"\bia\b"),
        (0.85, r"mod[eè]le de langage"),
        (0.80, r"algorithme"),
    ],
    "VIDEO_REFERENCE": [
        (0.90, r"(?:cette|la|notre) vid[eé]o"),
        (0.85, r"(?:dans|sur|au cours de) (?:cette|la) vid[eé]o"),
        (0.75, r"vid[eé]o"),
        (0.70, r"(?:regardes|regarde|regardez|visionnes) (?:cette|la|une) vid[eé]o"),
        (0.70, r"(?:fin|d[eé]but) (?:de )?(?:cette|la) vid[eé]o"),
    ],
    "CHANNEL_REFERENCE": [
        (0.90, r"(?:notre|la|ma|ta) cha[iî]ne"),
        (0.85, r"abonne[- ]toi"),
        (0.80, r"abonnez[- ]vous"),
        (0.70, r"cha[iî]ne"),
    ],
    "SERIES_REFERENCE": [
        (0.90, r"s[eé]rie (?:de|d['’])?vid[eé]os?"),
        (0.85, r"dans (?:cette|la|une) s[eé]rie"),
        (0.80, r"prochaine vid[eé]o"),
        (0.80, r"[eé]pisode"),
        (0.75, r"dans (?:cette|la) s[eé]rie de vid[eé]os"),
    ],
    "AUDIENCE_REFERENCE": [
        (0.90, r"des gens comme toi"),
        (0.85, r"(?:les|des) spectateurs"),
        (0.80, r"vous qui (?:regardez|ecoutez|[eé]coutez)"),
        (0.80, r"t[eé]l[eé]spectateurs?"),
        (0.75, r"le spectateur"),
    ],
    "PRESENTATION": [
        (0.90, r"(?:je vais|je voudrais|je veux|je m['’]attacherai) (?:vous|te)? ?(?:pr[eé]senter|montrer|expliquer|guider)"),
        (0.85, r"voici (?:une|ma|notre|ce)"),
        (0.85, r"aujourd['’]hui (?:nous|je|on) allons (?:voir|d[c]ouvrir|aborder)"),
        (0.85, r"dans ce (?:chapitre|short|vid[eé]o)"),
        (0.80, r"nous allons (?:voir|d[c]ouvrir|aborder)"),
        (0.80, r"(?:je te|je vous) (?:partage|pr[eé]sente) (?:cette|une) (?:pri[eè]re|id[eé]e|chose)"),
        (0.75, r"bienvenue sur (?:la|notre) cha[iî]ne"),
    ],
    "CONTENT_EXPLANATION": [
        (0.90, r"ce que nous abordons ici"),
        (0.90, r"le but de (?:cette|la) (?:pri[eè]re|vid[eé]o|chose|s[ée]rie)"),
        (0.85, r"(?:un|le) moyen puissant (?:et|de)"),
        (0.85, r"cette pri[eè]re (?:consiste|a pour but|vise)"),
        (0.80, r"(?:c['’]est|il s['’]agit) d['’]un moyen"),
        (0.80, r"(?:en d['’]autres termes|en clair)"),
        (0.75, r"dans cette vid[eé]o (?:nous|je|tu|vous)"),
    ],
    "SCRIPT_REFERENCE": [
        (0.90, r"(?:ce|le|mon|notre) script"),
        (0.80, r"le texte (?:g[eé]n[eé]r[eé]|produit)"),
        (0.75, r"cet enregistrement"),
    ],
    "PROCESS_REFERENCE": [
        (0.90, r"application qui (?:g[eé]n[eé]re|produit|cr[eé]e)"),
        (0.85, r"outil qui (?:g[eé]n[eé]re|produit|cr[eé]e)"),
        (0.85, r"par l['’]aide d['’]une application"),
        (0.80, r"un logiciel qui"),
        (0.75, r"le processus"),
        (0.75, r"le syst[eè]me"),
    ],
    "SELF_REFERENCE": [
        (0.95, r"je suis (?:une|un) (?:ia|intelligence artificielle|assistant|robot|logiciel|programme)"),
        (0.90, r"moi qui te parle"),
        (0.80, r"(?:en tant que|je suis) (?:g[eé]n[eé]rateur|programme|application)"),
    ],
    "PRAYER_DESCRIPTION": [
        (0.90, r"je te partage (?:cette|une) pri[eè]re"),
        (0.90, r"ceci est (?:une|la) pri[eè]re"),
        (0.85, r"voici une pri[eè]re pour"),
        (0.80, r"cette pri[eè]re t['’]aide"),
        (0.75, r"une pri[eè]re (?:qui|conçue|concue|destin[eé]e) pour"),
    ],
    "FUTURE_EPISODE_REFERENCE": [
        (0.85, r"prochainement"),
        (0.85, r"dans la prochaine (?:vid[eé]o|[eé]pisode)"),
        (0.80, r"la prochaine fois"),
        (0.75, r"(?:reste|restez) (?:connect[eé]|à l['’][eé]coute|a l['’]ecoute)"),
    ],
    "CALL_TO_ACTION": [
        (0.90, r"abonne[- ]toi"),
        (0.85, r"abonnez[- ]vous"),
        (0.85, r"laisse (?:un|ton) like"),
        (0.80, r"laissez (?:un|votre) like"),
        (0.80, r"n['’]oublie pas de t['’]abonner"),
        (0.80, r"commente"),
        (0.75, r"commentez"),
        (0.80, r"partage (?:cette|la) vid[eé]o"),
        (0.75, r"clique sur (?:le bouton|j['’]aime)"),
    ],
}

_CATEGORIES_EN = {
    "META_GENERATION": [
        (0.95, r"generated (?:automatically|by (?:an )?(?:ai|artificial intelligence))"),
        (0.90, r"(?:produced|created|made) (?:automatically|by (?:an )?ai|by software)"),
        (0.80, r"automation"),
    ],
    "AI_REFERENCE": [
        (0.95, r"artificial intelligence"),
        (0.90, r"\bai\b"),
        (0.85, r"language model"),
        (0.80, r"algorithm"),
    ],
    "VIDEO_REFERENCE": [
        (0.90, r"(?:this|the|our) video"),
        (0.85, r"(?:in|on|during) (?:this|the) video"),
        (0.75, r"\bvideo\b"),
        (0.70, r"(?:watch|watching) (?:this|the) video"),
    ],
    "CHANNEL_REFERENCE": [
        (0.90, r"(?:our|the|my|your) channel"),
        (0.85, r"subscribe to"),
        (0.70, r"\bchannel\b"),
    ],
    "SERIES_REFERENCE": [
        (0.90, r"(?:series|sequence) of videos?"),
        (0.85, r"in (?:this|the|a) series"),
        (0.80, r"next video"),
        (0.80, r"episode"),
    ],
    "AUDIENCE_REFERENCE": [
        (0.90, r"people like you"),
        (0.85, r"(?:the|those) viewers?"),
        (0.80, r"you who (?:watch|are listening)"),
        (0.75, r"viewer"),
    ],
    "PRESENTATION": [
        (0.90, r"(?:i (?:will|am going to|wish to|would like to)|let me) (?:present|show|explain|guide)"),
        (0.85, r"here (?:is|are) (?:a|my|our)"),
        (0.85, r"today we('re| will) (?:look|talk|explore|discover)"),
        (0.85, r"in this (?:chapter|short|video)"),
        (0.80, r"we will (?:look|talk|explore|discover)"),
        (0.80, r"i am sharing (?:this|a)"),
        (0.75, r"welcome to (?:the|our) channel"),
    ],
    "CONTENT_EXPLANATION": [
        (0.90, r"what we are covering here"),
        (0.90, r"the (?:purpose|goal) of (?:this|the) (?:prayer|video|series)"),
        (0.85, r"(?:a|the) powerful way to"),
        (0.85, r"this prayer (?:consists|aims to)"),
        (0.80, r"(?:it['’]?s|it is) a way to"),
        (0.75, r"in this video (?:we|i|you)"),
    ],
    "SCRIPT_REFERENCE": [
        (0.90, r"(?:this|the|my|our) script"),
        (0.80, r"the (?:generated|produced) text"),
    ],
    "PROCESS_REFERENCE": [
        (0.90, r"application that (?:generates|produces|creates)"),
        (0.85, r"tool that (?:generates|produces|creates)"),
        (0.85, r"with the help of an application"),
        (0.80, r"software that"),
        (0.75, r"the process"),
        (0.75, r"the system"),
    ],
    "SELF_REFERENCE": [
        (0.95, r"i am (?:an|a) (?:ai|artificial intelligence|assistant|robot|software|program)"),
        (0.90, r"the one speaking to you"),
        (0.80, r"(?:as|being) (?:a|an) (?:generator|program|application)"),
    ],
    "PRAYER_DESCRIPTION": [
        (0.90, r"i am sharing (?:this|a) prayer"),
        (0.90, r"this is (?:a|the) prayer"),
        (0.85, r"here is a prayer for"),
        (0.80, r"this prayer helps you"),
        (0.75, r"a prayer (?:that|designed) to"),
    ],
    "FUTURE_EPISODE_REFERENCE": [
        (0.85, r"coming soon"),
        (0.85, r"in the next (?:video|episode)"),
        (0.80, r"next time"),
        (0.75, r"(?:stay|keep) tuned"),
    ],
    "CALL_TO_ACTION": [
        (0.90, r"subscribe"),
        (0.85, r"hit (?:the|that) (?:like|subscribe) button"),
        (0.80, r"don['’]t forget to subscribe"),
        (0.80, r"leave (?:a|your) (?:like|comment)"),
        (0.75, r"comment below"),
        (0.80, r"share (?:this|the) video"),
        (0.75, r"click the button"),
    ],
}


def _patterns(langue="fr"):
    return _CATEGORIES_FR if langue != "en" else _CATEGORIES_EN


# ---------------------------------------------------------------------------
# Phrases « vie réelle » : mentionner une vidéo/une chaîne dans un contexte de
# vie quotidienne est LÉGITIME (« Seigneur, tu connais les vidéos que je
# regarde »). On CAPE la confiance → non bloquant, signalé au critic.
# ---------------------------------------------------------------------------

_LIFE_CONTEXT = [
    r"(?:les|des|ces) vid[eé]os? que (?:je|tu|on) (?:regarde|regardes|connais|connais)",
    r"(?:je|tu) regarde(?:s)? (?:des|les) vid[eé]os",
    r"vid[eé]os? (?:de|sur) (?:football|musique|films?|s[ée]ries?)",
    r"cha[iî]nes? (?:de|que) (?:je|tu|nous|vous) (?:regarde|regardes|suivons|suivez)",
    r"\bchannel[s]? that (?:i|you|we) (?:watch|follow)",
    r"\bvideo[s]? that (?:i|you|we) (?:watch|watched|know)",
]
_LIFE_CONTEXT_RE = re.compile("|".join(_LIFE_CONTEXT), re.IGNORECASE)

_SEUIL_BLOQUANT = 0.7


# Sévérité par catégorie pour le score de pureté (déductions, clampées).
_SEVERITE = {
    "META_GENERATION": 40,
    "AI_REFERENCE": 35,
    "SCRIPT_REFERENCE": 30,
    "PROCESS_REFERENCE": 30,
    "SELF_REFERENCE": 30,
    "VIDEO_REFERENCE": 25,
    "CHANNEL_REFERENCE": 25,
    "SERIES_REFERENCE": 25,
    "CONTENT_EXPLANATION": 25,
    "AUDIENCE_REFERENCE": 20,
    "CALL_TO_ACTION": 20,
    "PRAYER_DESCRIPTION": 20,
    "PRESENTATION": 15,
    "FUTURE_EPISODE_REFERENCE": 15,
}

# Catégories toujours bloquantes (hors commutateurs *_BLOCKED dédiés).
_BLOQUEES_PAR_DEFAUT = {
    "META_GENERATION", "PRESENTATION", "CONTENT_EXPLANATION",
    "SCRIPT_REFERENCE", "PROCESS_REFERENCE", "SELF_REFERENCE",
    "PRAYER_DESCRIPTION", "FUTURE_EPISODE_REFERENCE",
}

# Catégories contrôlées par un commutateur *_BLOCKED explicite.
_MAP_BLOCAGE = {
    "AI_REFERENCE": "AI_REFERENCE_BLOCKED",
    "VIDEO_REFERENCE": "VIDEO_REFERENCE_BLOCKED",
    "AUDIENCE_REFERENCE": "AUDIENCE_REFERENCE_BLOCKED",
    "CHANNEL_REFERENCE": "CHANNEL_REFERENCE_BLOCKED",
    "SERIES_REFERENCE": "SERIES_REFERENCE_BLOCKED",
    "CALL_TO_ACTION": "CALL_TO_ACTION_BLOCKED",
}


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def config_guard(cfg=None):
    """Extrait le bloc content_guard (config pleine ou bloc déjà extrait)."""
    if cfg is None:
        cfg = paths.lire_config()
    if not isinstance(cfg, dict):
        return {}
    if isinstance(cfg.get("content_guard"), dict):
        return cfg["content_guard"]
    pe = cfg.get("prayer_engine")
    if isinstance(pe, dict) and isinstance(pe.get("content_guard"), dict):
        return pe["content_guard"]
    return {}


def categories_bloquees(cfg=None):
    """Ensemble des catégories qui déclenchent une réécriture (mode non off)."""
    cg = config_guard(cfg)
    if str(cg.get("CONTENT_MODE", "strict")).lower() == "off":
        return set()
    bloquées = set(_BLOQUEES_PAR_DEFAUT)
    for cat, cle in _MAP_BLOCAGE.items():
        if cg.get(cle, True):
            bloquées.add(cat)
    return bloquées


# ---------------------------------------------------------------------------
# Détection
# ---------------------------------------------------------------------------

def _extrait(texte, pos, marge=45):
    return texte[max(0, pos - marge):pos + marge].strip()


def detecter_categories(texte, langue="fr"):
    """
    Retourne la liste des occurrences hors-cadre : [{categorie, confiance,
    raison, position, extrait, incertain}].
    `incertain=True` : contexte « vie réelle » (confiance capée) → à signaler
    au critic, jamais à supprimer.
    """
    if not texte or not texte.strip():
        return []
    resultats = []
    for categorie, regles in _patterns(langue).items():
        for confiance, pat in regles:
            for m in re.finditer(pat, texte, flags=re.IGNORECASE):
                extrait = _extrait(texte, m.start())
                incertain = False
                conf = confiance
                # Protection vie réelle : une mention « vidéo » dans une phrase
                # de vie quotidienne n'est PAS une référence au contenu.
                if _LIFE_CONTEXT_RE.search(extrait):
                    incertain = True
                    conf = min(conf, 0.3)
                resultats.append({
                    "categorie": categorie,
                    "confiance": conf,
                    "raison": pat,
                    "position": m.start(),
                    "extrait": extrait,
                    "incertain": incertain,
                })
    # Tri : position croissante (ordre de lecture), les plus sûres d'abord.
    resultats.sort(key=lambda r: (r["position"], -r["confiance"]))
    return resultats


# ---------------------------------------------------------------------------
# Score de pureté
# ---------------------------------------------------------------------------

def score_purete(texte, langue="fr", hits=None):
    """
    Note prayer_purity 0..100. 100 = immersion totale dans la prière.
    Déductions pondérées par sévérité de catégorie + répétition (capée).
    Les hits « incertains » (vie réelle) ne comptent pas.
    """
    if not texte or not texte.strip():
        return 0
    if hits is None:
        hits = detecter_categories(texte, langue)
    from collections import Counter
    compteur = Counter(h["categorie"] for h in hits if not h.get("incertain"))
    if not compteur:
        return 100
    penalite = 0
    for cat, nb in compteur.items():
        sev = _SEVERITE.get(cat, 20)
        # répétition : +5 par occurrence supplémentaire, sans dépasser 2× la sévérité
        penalite += min(sev + 5 * (nb - 1), sev * 2)
    return max(0, min(100, round(100 - penalite)))


# ---------------------------------------------------------------------------
# Porte de décision
# ---------------------------------------------------------------------------

def verifier_texte(texte, langue="fr", cfg=None):
    """
    Porte CONTENT INTENT / META / AUDIENCE / PRAYER PURITY.
    Returns: {ok, purete, violations, categories, guard_active}
    ok = aucune violation bloquante ET purete >= MIN_PRAYER_PURITY.
    """
    cg = config_guard(cfg)
    if not cg.get("enabled", True):
        return {"ok": True, "purete": 100, "violations": [],
                "categories": [], "guard_active": False}
    min_purete = int(cg.get("MIN_PRAYER_PURITY", 85))
    bloquees = categories_bloquees(cfg)
    hits = detecter_categories(texte, langue)
    violations = [
        h for h in hits
        if not h.get("incertain")
        and h["categorie"] in bloquees
        and h["confiance"] >= _SEUIL_BLOQUANT
    ]
    purete = score_purete(texte, langue, hits)
    ok = (not violations) and purete >= min_purete
    return {
        "ok": ok,
        "purete": purete,
        "violations": violations,
        "categories": sorted({h["categorie"] for h in hits if not h.get("incertain")}),
        "guard_active": True,
    }


def problemes_meta(res):
    """Convertit un résultat de verifier_texte en liste de chaînes (critic)."""
    out = []
    for v in res.get("violations", []):
        out.append(
            f"meta {v['categorie']} (confiance {v['confiance']:.2f}) : "
            f"« {v['extrait'][:60]} »"
        )
    if res.get("guard_active") and not res.get("ok") and not out:
        out.append(f"purete trop basse ({res.get('purete')}/100)")
    return out


# ---------------------------------------------------------------------------
# Log au format spec
# ---------------------------------------------------------------------------

def log_guard(statut, categorie=None, confiance=None, raison=None, action=None):
    if str(statut).upper() == "ACCEPTED":
        print(f"[CONTENT-GUARD] Status: ACCEPTED / {raison or 'ok'} / "
              f"Action: {action or 'proceed'}")
        return
    conf = f"{confiance:.2f}" if isinstance(confiance, (int, float)) else str(confiance or "-")
    print(f"[CONTENT-GUARD] Status: {str(statut).upper()} / "
          f"Category: {categorie or '-'} / Confidence: {conf} / "
          f"Reason: {raison or '-'} / Action: {action or '-'}")


# ---------------------------------------------------------------------------
# Réécriture bornée
# ---------------------------------------------------------------------------

def consigne_reecriture(violations, langue="fr"):
    cats = sorted({v["categorie"] for v in violations})
    raisons = "; ".join(v["extrait"][:70] for v in violations[:6])
    if langue == "en":
        return (
            "REWRITE INSTRUCTION (CONTENT INTENT GUARD): this text breaks the "
            "prayer frame. It contains META content to remove — categories: "
            f"{', '.join(cats)} (e.g.: {raisons}).\n"
            "Do NOT just delete isolated words: rewrite the whole sentence so "
            "it prays DIRECTLY to God, naturally and timelessly (e.g. "
            "\"Lord, today we entrust you with...\").\n"
            "Forbidden: any mention of video, AI, automatic generation, "
            "channel, series, viewers, subscribe, like, comment, share, date, "
            "or description of the content. The prayer must stay a "
            "conversation with God."
        )
    return (
        "CONSIGNE DE REECRITURE (CONTENT INTENT GUARD) : ce texte sort du "
        "cadre d'une priere. Il contient du contenu META a supprimer — "
        f"categories : {', '.join(cats)} (dont : {raisons}).\n"
        "Ne te contente PAS de retirer des mots isoles : reformule la phrase "
        "entiere pour qu'elle prie DIRECTEMENT Dieu, de facon naturelle et "
        "intemporelle (ex. « Seigneur, aujourd'hui nous te confions... »).\n"
        "Interdits : toute mention de video, IA, generation automatique, "
        "chaine, serie, spectateurs, abonnement, like, commentaire, partage, "
        "date, ou description du contenu. La priere doit rester une "
        "conversation a Dieu."
    )


def _appeler_llm(prompt, modele=None, temperature=0.7, max_tokens=1500, timeout=300):
    try:
        from llm import appeler_llm
    except ImportError:
        sys.path.insert(0, str(paths.MODULES_DIR))
        from llm import appeler_llm
    try:
        return appeler_llm(prompt, modele=modele, temperature=temperature,
                           max_tokens=max_tokens, timeout=timeout).strip() or None
    except Exception:
        return None


def _modele_critic(cfg=None):
    if cfg is None:
        cfg = paths.lire_config()
    try:
        pe = cfg.get("prayer_engine") or {}
        m = pe.get("critic_model") or pe.get("writer_model")
        return m if m else None  # None → llm.py utilisera le défaut (mistral)
    except Exception:
        return None


def reecrire_si_necessaire(texte, langue="fr", cfg=None, max_essais=None):
    """
    Boucle de réécriture BORNÉE : si verifier_texte rejette, relance l'IA avec
    consigne_reecriture (température 0.7), puis re-vérifie. S'arrête après
    MAX_CONTENT_REWRITE_ATTEMPTS — au-delà, le texte est accepté avec warning
    (le critic tranchera), jamais de boucle infinie.

    Returns: {texte, ok, purete, revisions, notes, guard_active}
    """
    if cfg is None:
        cfg = paths.lire_config()
    cg = config_guard(cfg)
    if not cg.get("enabled", True):
        return {"texte": texte, "ok": True, "purete": 100, "revisions": 0,
                "notes": [], "guard_active": False}
    if max_essais is None:
        max_essais = max(1, int(cg.get("MAX_CONTENT_REWRITE_ATTEMPTS", 2)))
    revisions = 0
    notes = []

    for essai in range(max_essais):
        res = verifier_texte(texte, langue, cfg)
        if res["ok"]:
            log_guard("ACCEPTED", None, None, f"purete {res['purete']}", "proceed")
            return {"texte": texte, "ok": True, "purete": res["purete"],
                    "revisions": revisions, "notes": notes, "guard_active": True}
        for v in res["violations"]:
            log_guard("REJECTED", v["categorie"], v["confiance"], v["extrait"][:60], "rewrite")
        if essai >= max_essais - 1:
            notes.append("contenu meta persistant apres %d essais (le critic tranchera) : %s"
                         % (max_essais, "; ".join(sorted({v['categorie'] for v in res['violations']}))))
            log_guard("ACCEPTED", None, None,
                      "purete %d apres %d essais (critic tranchera)" % (res["purete"], max_essais),
                      "flag-to-critic")
            return {"texte": texte, "ok": False, "purete": res["purete"],
                    "revisions": revisions, "notes": notes, "guard_active": True}
        consigne = consigne_reecriture(res["violations"], langue)
        nouveau = _appeler_llm(consigne + "\n\nTEXTE A REFORMULER :\n" + texte,
                               modele=_modele_critic(cfg), temperature=0.7, max_tokens=1500)
        if not nouveau:
            notes.append("echec reecriture LLM (texte conserve tel quel)")
            return {"texte": texte, "ok": False, "purete": res["purete"],
                    "revisions": revisions, "notes": notes, "guard_active": True}
        texte = nouveau
        revisions += 1
        notes.append("reecriture content-guard %d : %s"
                     % (revisions, "; ".join(sorted({v['categorie'] for v in res['violations']}))))

    # Point de sécurité (théoriquement inatteignable) : pas de boucle infinie.
    return {"texte": texte, "ok": False, "purete": res["purete"],
            "revisions": revisions, "notes": notes, "guard_active": True}


# ---------------------------------------------------------------------------
# Validation LLM finale (une seule fois par vidéo, sur la prière assemblée)
# ---------------------------------------------------------------------------

def valider_priere_llm(texte, langue="fr", cfg=None):
    """
    Validation FINALE avant TTS : demande au modèle de noter la pureté (0-100),
    de rendre un verdict ACCEPTED/REJECTED et de lister les raisons (structure
    méta à corriger). Coût ~3-4 min sur Ollama CPU — UN appel par vidéo.
    En cas d'échec de parsing, on retombe sur le score déterministe.
    """
    if cfg is None:
        cfg = paths.lire_config()
    cg = config_guard(cfg)
    if not cg.get("enabled", True) or not cg.get("llm_final_validation", True):
        det = verifier_texte(texte, langue, cfg)
        return {"active": False, "purete": det["purete"],
                "verdict": "ACCEPTED" if det["ok"] else "REJECTED",
                "raisons": problemes_meta(det)}
    langue_nom = "francais" if langue == "fr" else "anglais"
    prompt = (
        "Tu es le VALIDATEUR FINAL d'une priere chretienne destinee a etre "
        "ECOUTEE. Ta seule mission : detecter toute sortie du cadre de la "
        "priere (contenu meta) dans le texte ci-dessous.\n"
        "Categories de contenu meta a rejeter : META_GENERATION (genere "
        "automatiquement), AI_REFERENCE (IA, intelligence artificielle), "
        "VIDEO_REFERENCE (cette video, regarder la video), CHANNEL_REFERENCE "
        "(notre chaine, abonne-toi), SERIES_REFERENCE (serie de videos), "
        "AUDIENCE_REFERENCE (des gens comme toi, les spectateurs), "
        "PRESENTATION (aujourd'hui nous allons voir, je vais vous presenter), "
        "CONTENT_EXPLANATION (description du contenu), SCRIPT_REFERENCE, "
        "PROCESS_REFERENCE (application qui genere), SELF_REFERENCE (je suis "
        "une IA), PRAYER_DESCRIPTION (je te partage une priere), "
        "FUTURE_EPISODE_REFERENCE (prochainement), CALL_TO_ACTION (like, "
        "abonnement, partage), date/annee.\n"
        "IMPORTANT : une phrase de VIE quotidienne (« Seigneur, tu connais les "
        "videos que je regarde ») est LEGITIME — ne la rejette pas.\n"
        "Reponds UNIQUEMENT en JSON (aucun autre texte) : "
        "{\"purete\": <entier 0-100>, \"verdict\": \"ACCEPTED\" ou \"REJECTED\", "
        "\"raisons\": [\"courtes raisons en " + langue_nom + ", ou []]}\n\n"
        "TEXTE A VALIDER :\n" + texte[:4000]
    )
    reponse = _appeler_llm(prompt, modele=_modele_critic(cfg), temperature=0.0,
                           max_tokens=600)
    det = verifier_texte(texte, langue, cfg)
    if reponse:
        try:
            import json
            # Extraire le premier objet JSON
            match = re.search(r"\{.*\}", reponse, re.DOTALL)
            if match:
                data = json.loads(match.group())
                purete = max(0, min(100, int(data.get("purete", det["purete"]))))
                verdict = str(data.get("verdict", "ACCEPTED")).upper()
                raisons = data.get("raisons") or []
                if not isinstance(raisons, list):
                    raisons = [str(raisons)]
                return {"active": True, "purete": purete, "verdict": verdict,
                        "raisons": raisons}
        except Exception:
            pass
    # Fallback déterministe
    log_guard("ACCEPTED" if det["ok"] else "REJECTED", None, None,
              "fallback det", "proceed" if det["ok"] else "flag-to-critic")
    return {"active": True, "purete": det["purete"],
            "verdict": "ACCEPTED" if det["ok"] else "REJECTED",
            "raisons": problemes_meta(det)}


# ---------------------------------------------------------------------------
# Auto-test
# ---------------------------------------------------------------------------

_BONNES_PRIERES = [
    "Seigneur, aujourd'hui je viens à toi avec tout ce qui pèse sur mon cœur. "
    "Donne-moi ta paix, éclaire mon chemin et garde-moi dans ton amour. Amen.",
    "Père, je te confie ma famille. Veille sur chacun des miens, protège-les "
    "et remplis leur cœur de ta joie. Amen.",
    "Dieu de grâce, je dépose devant toi mes inquiétudes. Tu connais mes "
    "besoins avant même que je les dise. Fortifie ma foi et apprends-moi à te "
    "faire confiance. Amen.",
    "Seigneur Jésus, sois près de moi quand la nuit semble longue. Porte ma "
    "fatigue et rends-moi ta force. Amen.",
    "Père céleste, apprends-moi à pardonner comme tu me pardonnes. Purifie mon "
    "cœur et guide mes pas dans ta vérité. Amen.",
    "Dieu fidèle, tu es mon rocher et mon refuge. Quand tout vacille, je sais "
    "que tu tiens ferme. Merci pour ta fidélité qui ne change jamais. Amen.",
    "Seigneur, je te présente mon travail et mes projets. Que ton Esprit me "
    "conduise, que ma bouche ne dise que la vérité. Amen.",
    "Père, guéris ceux que j'aime, ceux qui souffrent en silence, ceux qui "
    "ont perdu espoir. Touche-les de ta main. Amen.",
    "Seigneur, apprends-moi à t'attendre. Dans l'attente, donne-moi la paix "
    "de ceux qui savent que tu es bon. Amen.",
    "Dieu de toute consolation, reçois ma gratitude pour ta présence au "
    "milieu de mes tempêtes. Tu es avec moi, je ne crains rien. Amen.",
    "Seigneur, tu connais les vidéos que je regarde et les pensées qui "
    "m'occupent. Purifie ce que tu vois, donne-moi un cœur droit. Amen.",
]

_MAUVAIS_TEXTES = [
    ("META_GENERATION", "Cette prière est générée automatiquement par une intelligence artificielle pour vous accompagner chaque jour."),
    ("AI_REFERENCE", "Ce texte a été produit par une IA, mais il reste sincère."),
    ("VIDEO_REFERENCE", "Dans cette vidéo, nous allons prier ensemble pour la protection."),
    ("CHANNEL_REFERENCE", "N'oublie pas de t'abonner à notre chaîne pour ne rien manquer."),
    ("SERIES_REFERENCE", "Dans cette série de vidéos, je m'attacherai à te guider pas à pas."),
    ("AUDIENCE_REFERENCE", "Je m'attacherai à guider des gens comme toi vers une expérience spirituelle plus profonde."),
    ("PRESENTATION", "Aujourd'hui nous allons voir comment prier pour un besoin précis."),
    ("CONTENT_EXPLANATION", "Ce que nous abordons ici est la prière chrétienne automatisée – un moyen puissant et accessible de communiquer avec Dieu en toute simplicité."),
    ("SCRIPT_REFERENCE", "Ce script a été rédigé automatiquement pour votre confort."),
    ("PROCESS_REFERENCE", "Par l'aide d'une application qui génère des psaumes bibliques personnalisés pour chaque moment de vie."),
    ("SELF_REFERENCE", "Je suis une IA qui écrit cette prière pour toi."),
    ("PRAYER_DESCRIPTION", "Je te partage cette prière pour fortifier ta foi au quotidien."),
    ("FUTURE_EPISODE_REFERENCE", "Prochainement, nous aborderons la prière du matin."),
    ("CALL_TO_ACTION", "Abonne-toi et laisse un like si cette vidéo t'a aidé."),
]


def self_test():
    print("[CONTENT-GUARD] Auto-test du détecteur...\n")
    nb_ok = 0
    nb_echec = 0

    # 1. Bonnes prières → aucune violation, pureté haute
    for i, texte in enumerate(_BONNES_PRIERES, 1):
        res = verifier_texte(texte, "fr")
        if res["ok"] and res["purete"] >= 85:
            nb_ok += 1
            print(f"  bon {i:2d}: OK (purete {res['purete']})")
        else:
            nb_echec += 1
            print(f"  bon {i:2d}: ECHEC purete={res['purete']} violations={[v['categorie'] for v in res['violations']]}")

    # 2. Textes volontairement mauvais → catégorie attendue détectée (>= 0.7)
    for cat, texte in _MAUVAIS_TEXTES:
        hits = detecter_categories(texte, "fr")
        attendu = [h for h in hits if h["categorie"] == cat and h["confiance"] >= 0.7]
        if attendu:
            nb_ok += 1
            print(f"  mauvais {cat:24s}: OK  (confiance {max(h['confiance'] for h in attendu):.2f})")
        else:
            nb_echec += 1
            trouve = ", ".join(sorted({h['categorie'] for h in hits if h['confiance'] >= 0.7}))
            print(f"  mauvais {cat:24s}: ECHEC (détecté: {trouve or 'rien'})")

    # 3. Faux positif : phrase de vie → NON bloquant (incertain)
    vie = _BONNES_PRIERES[-1]
    hits_vie = detecter_categories(vie, "fr")
    bloquant_vie = [h for h in hits_vie if not h.get("incertain") and h["confiance"] >= 0.7]
    res_vie = verifier_texte(vie, "fr")
    if res_vie["ok"] and not bloquant_vie:
        nb_ok += 1
        print("  vie      : OK  (mention « vidéos » légitime, non bloquante)")
    else:
        nb_echec += 1
        print(f"  vie      : ECHEC bloquant={[h['categorie'] for h in bloquant_vie]}")

    print(f"\n[CONTENT-GUARD] {nb_ok} OK / {nb_ok + nb_echec}")
    return nb_echec


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Content Intent Guard — auto-test")
    ap.add_argument("--self-test", action="store_true", help="lance l'auto-test")
    ap.add_argument("--verifier", metavar="TEXTE", help="vérifie un texte")
    ap.add_argument("--langue", default="fr", help="fr ou en")
    args = ap.parse_args()
    if args.self_test:
        echec = self_test()
        sys.exit(1 if echec else 0)
    if args.verifier:
        import json as _json
        res = verifier_texte(args.verifier, args.langue)
        print(_json.dumps(res, ensure_ascii=False, indent=2))
