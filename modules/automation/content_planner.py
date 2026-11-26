# -*- coding: utf-8 -*-
"""
content_planner.py — Planificateur de contenu automatique

Analyse les tendances YouTube et les performances passees
pour suggerer le meilleur contenu a produire.
"""

import json
import sys
import re
import hashlib
import unicodedata
from pathlib import Path
from datetime import datetime, timedelta

sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from core.profiles.profile_manager import get_manager as get_profile_manager


def _lire_config():
    try:
        from core import paths
        return paths.lire_config()
    except:
        return {}


def _appeler_llm(prompt, modele="mistral", temperature=0.4, timeout=30):
    """Interroge le LLM configure (Ollama local ou OmniRoute cloud)"""
    try:
        from llm import appeler_llm as _llm
    except ImportError:
        sys.path.insert(0, str(Path(__file__).parent.parent))
        from llm import appeler_llm as _llm
    try:
        return _llm(prompt, modele=modele, temperature=temperature,
                    max_tokens=512, timeout=timeout).strip() or None
    except Exception:
        return None


def analyser_tendances_youtube(channel_id=None):
    """
    Analyse les tendances YouTube si l'API est configuree.
    Retourne les sujets qui performent le mieux.
    """
    config = _lire_config()
    if not config.get("youtube_api_key"):
        return None

    try:
        from modules.youtube_analyzer.youtube_stats import analyser_performances, chercher_chaine
        # Utiliser la chaine passee ou chercher la chaine du profil
        cid = channel_id
        if not cid:
            # Chercher une chaine par defaut (celle du profil actif)
            profil_id = config.get("profil_actif", "prayer")
            pm = get_profile_manager()
            profil = pm.charger(profil_id)
            channel_name = None
            if profil:
                channel_name = profil.get("manifest", {}).get("youtube_channel")
            if channel_name:
                cid = chercher_chaine(channel_name)

        if not cid:
            return None

        resultat = analyser_performances(cid)
        return resultat
    except:
        return None


def suggerer_contenu(profil_id="prayer", tendances=None, titres_exclus=None,
                     channel_settings=None):
    """
    Utilise l'IA pour suggerer le prochain contenu a produire.
    Prend en compte les tendances YouTube, les regles du profil,
    et les contenus deja produits.
    """
    config = _lire_config()

    # Charger le profil historique, puis laisser le profil de chaîne moderne
    # fournir ses règles effectives. Les deux systèmes coexistent encore dans
    # les anciens projets ; la chaîne ne doit jamais hériter d'une langue ou
    # d'un thème d'un autre compte.
    pm = get_profile_manager()
    profil = pm.charger(profil_id)
    manifest = (profil or {}).get("manifest", {})
    nom_profil = manifest.get("name", profil_id)
    type_contenu = manifest.get("type_contenu", "generic")
    langue = manifest.get("langue", "fr")
    if channel_settings:
        from core.channels.context import channel_content_type, channel_language
        nom_profil = str(channel_settings.get("name") or nom_profil)
        type_contenu = channel_content_type(channel_settings, type_contenu)
        langue = channel_language(channel_settings, langue)
    elif not profil:
        return {"erreur": "Profil introuvable"}

    # Charger les projets existants
    projects_path = Path(__file__).parent.parent.parent / "projects"
    sujets_existants = []
    titres_historique = []
    if projects_path.exists():
        for p in sorted(projects_path.iterdir(), reverse=True)[:20]:
            pjson = p / "project.json"
            if pjson.exists():
                try:
                    with open(pjson, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    sujets_existants.append(data.get("sujet", p.name)[:60])
                    titre_existant = str(data.get("titre") or data.get("nom_lisible") or "").strip()
                    if titre_existant:
                        titres_historique.append(titre_existant[:100])
                except:
                    pass

    # --- Apprentissage depuis l'audit de la chaine (ce qui MARCHE) ---
    # La collecte YouTube est bornée (au plus une fois par 24 h) afin de ne
    # pas gaspiller le quota à chaque slot, tout en intégrant les performances
    # les plus récentes dans les prochaines publications automatiques.
    audit_channel_id = str((channel_settings or {}).get("youtube_channel_id") or "").strip()
    _actualiser_audit_titres_si_necessaire(config, channel_id=audit_channel_id)
    lecons_audit = _charger_lecons_audit(audit_channel_id)
    lecons_str = ""
    if lecons_audit:
        lecons_str = "\nCE QUI MARCHE (apprentissage de l'audit de ta chaine):\n" + lecons_audit

    # --- Besoins des spectateurs (commentaires) ---
    besoins_str = _charger_besoins_commentaires(audit_channel_id)

    # Preparer le prompt pour l'IA
    tendances_str = ""
    if tendances:
        videos = tendances.get("videos", [])
        if videos:
            tendances_str = "\nVideos qui performent bien:\n"
            for v in videos[:5]:
                tendances_str += f"- {v.get('titre', '?')} ({v.get('vues', 0)} vues, {v.get('engagement', 0)}% engagement)\n"

    mots_gagnants = _mots_gagnants_audit(audit_channel_id)
    mots_gagnants_str = ", ".join(mots_gagnants[:6]) or "aucun mot-clé fiable disponible"
    titres_exclus = list(titres_exclus or []) + titres_historique
    exclus_str = "\n".join(f"- {titre}" for titre in titres_exclus[-20:]) or "Aucun"

    prompt = f"""Tu es un planificateur de contenu pour un profil YouTube.

Profil: {nom_profil}
Type de contenu: {type_contenu}
Langue: {langue}
{tendances_str}
{lecons_str}
{besoins_str}

Contenu deja produit (a eviter de repeter):
{chr(10).join(f'- {s}' for s in sujets_existants[:10]) if sujets_existants else 'Aucun contenu existant'}

Titres déjà réservés dans la programmation en cours (interdits) :
{exclus_str}

Mots-clés issus des vidéos qui ont le mieux performé sur cette chaîne :
{mots_gagnants_str}

Suggere UN sujet de contenu a produire maintenant, qui s'appuie SUR CE QUI MARCHE
deja (duree, mots, themes gagnants) et qui repond aux besoins des spectateurs.
Les besoins issus des commentaires sont des tendances collectives : ne crée jamais
un titre ou un sujet au nom d'une personne, et n'utilise aucun nom, pseudo, citation
ou détail personnel. Choisis un angle concret utile à plusieurs spectateurs, puis
varie réellement l'angle et la formulation par rapport aux contenus récents; ne
remplace pas seulement quelques mots d'un ancien titre. Le titre doit être puissant,
naturel, unique, utile à une personne réelle et contenir au moins un mot-clé gagnant pertinent. Interdit : date, numéro, "du jour",
"méditation guidée", "vidéo", "contenu", "automatique" ou une formule générique.
Reponds UNIQUEMENT au format JSON (sans markdown):
{{
  "titre": "titre du contenu",
  "description": "description courte",
  "type": "{type_contenu}",
  "raison": "pourquoi ce sujet maintenant",
  "mots_cles": ["mot1", "mot2", "mot3"],
  "duree_recommandee_minutes": <nombre entier>
}}"""

    # Duree recommandee par l'audit (fallback si l'IA ne repond pas)
    import re as _re
    duree_audit = None
    if lecons_audit:
        m = _re.search(r"~(\d+(?:[.,]\d+)?) minutes", lecons_audit)
        if m:
            duree_audit = int(float(m.group(1).replace(",", ".")))

    reponse = _appeler_llm(prompt)
    if not reponse:
        # Fallback: suggestion par defaut (en tenant compte de ce qui marche)
        lecon_mot = ""
        if lecons_audit:
            m = _re.search(r"Mots qui marchent[^\n]*: ([^\n]+)", lecons_audit)
            if m:
                lecon_mot = m.group(1).strip().split(", ")[0]
        return _finaliser_suggestion_titre({
            "titre": _titre_fallback(type_contenu),
            "description": _description_fallback(type_contenu),
            "type": type_contenu,
            "raison": "Suggestion automatique (IA indisponible)",
            "mots_cles": [nom_profil.lower(), lecon_mot] if lecon_mot else [nom_profil.lower()],
            "duree_recommandee_minutes": duree_audit
        }, type_contenu, mots_gagnants, titres_exclus)

    # Extraire le JSON
    import re
    match = re.search(r'\{.*\}', reponse, re.DOTALL)
    if match:
        try:
            return _finaliser_suggestion_titre(
                json.loads(match.group()), type_contenu, mots_gagnants, titres_exclus
            )
        except:
            pass

    return _finaliser_suggestion_titre({
        "titre": _titre_fallback(type_contenu),
        "description": _description_fallback(type_contenu),
        "type": type_contenu,
        "raison": "Suggestion par defaut",
        "mots_cles": []
    }, type_contenu, mots_gagnants, titres_exclus)


# ---------------------------------------------------------------------------
# Nettoyage des suggestions (ni date, ni "automatique", ni "profil" dans les textes)
# ---------------------------------------------------------------------------

_TITRES_FALLBACK = [
    "Prière du matin pour commencer la journée avec foi",
    "Prière de paix pour le cœur et l'esprit",
    "Prière de reconnaissance envers Dieu",
    "Prière pour une famille bénie et protégée",
    "Prière de force dans les moments difficiles",
    "Prière du soir pour une nuit paisible",
    "Prière d'espérance pour un nouveau départ",
    "Prière de protection pour chaque jour",
    "Prière pour grandir dans la foi",
    "Prière de consolation pour les cœurs blessés",
]

_DESCRIPTIONS_FALLBACK = [
    "Une prière sincère pour fortifier la foi et apporter la paix du cœur.",
    "Un moment de recueillement pour se confier à Dieu et recevoir sa paix.",
    "Une prière pour déposer ses inquiétudes entre les mains du Seigneur.",
    "Une prière pour ressentir la présence et l'amour de Dieu dans sa vie.",
]


# Formulations qui n'apportent aucune promesse claire au spectateur. Elles ne
# sont jamais utilisées comme titre de publication automatique.
_TITRES_GENERIQUES = {
    "meditation", "meditation guidee", "priere du jour", "priere quotidienne",
    "moment de priere", "video inspirante", "contenu spirituel", "priere du matin",
    "priere du soir", "nouvelle video", "short", "video",
}


def _normaliser_titre(titre):
    """Normalisation pour comparer des titres sans faux doublons."""
    texte = unicodedata.normalize("NFKD", str(titre or ""))
    texte = "".join(c for c in texte if not unicodedata.combining(c)).lower()
    texte = re.sub(r"[^a-z0-9 ]+", " ", texte)
    return re.sub(r"\s+", " ", texte).strip()


def _titre_est_trop_proche(titre, titres_exclus):
    """Évite aussi les variantes presque identiques, pas seulement le même texte."""
    candidat = _normaliser_titre(titre)
    mots = set(candidat.split())
    if not candidat:
        return True
    for existant in titres_exclus or []:
        normalise = _normaliser_titre(existant)
        if candidat == normalise:
            return True
        autres = set(normalise.split())
        union = mots | autres
        if union and len(mots & autres) / len(union) >= 0.78:
            return True
    return False


def _trouver_audit_recent(channel_id=""):
    """Trouve le dernier audit de la bonne chaîne, jamais celui d'un autre profil."""
    from core import paths
    audits_dir = paths.DATA_DIR / "data" / "audits"
    try:
        for path in sorted(audits_dir.glob("audit_*.json"), key=lambda item: item.stat().st_mtime, reverse=True):
            audit = json.loads(path.read_text(encoding="utf-8"))
            if not channel_id:
                return path, audit
            audit_id = str(audit.get("channel_id") or (audit.get("chaine") or {}).get("id") or "").strip()
            if audit_id == str(channel_id):
                return path, audit
    except (OSError, ValueError, TypeError):
        pass
    return None, {}


def _mots_gagnants_audit(channel_id=""):
    """Lit les mots-clés du dernier audit de chaîne, sans inventer de données."""
    from core import paths
    try:
        _, audit = _trouver_audit_recent(channel_id)
        if not audit:
            return []
        motifs = audit.get("patterns", {}).get("motifs_gagnants", [])
        mots = [str(item.get("mot", "")).strip() for item in motifs]
        return [mot for mot in mots if len(_normaliser_titre(mot)) >= 3][:8]
    except (OSError, ValueError, TypeError):
        return []


def _actualiser_audit_titres_si_necessaire(config, max_age_hours=24, channel_id=""):
    """Rafraîchit l'audit de la chaîne avant une nouvelle programmation.

    Aucun appel n'est fait sans clé API, sans audit existant ou si les données
    sont déjà récentes. L'échec réseau conserve simplement le dernier audit
    valide : il ne doit jamais empêcher la création d'une vidéo.
    """
    if not config.get("youtube_api_key"):
        return False
    from core import paths
    audits_dir = paths.DATA_DIR / "data" / "audits"
    try:
        dernier, ancien = _trouver_audit_recent(channel_id)
        if not dernier:
            return False
        age = datetime.now().timestamp() - dernier.stat().st_mtime
        if age < max_age_hours * 3600:
            return False
        audit_channel_id = str(ancien.get("channel_id") or ancien.get("chaine", {}).get("id") or "").strip()
        if not audit_channel_id:
            return False
        from modules.youtube_analyzer.channel_audit import auditer_chaine, sauvegarder_audit
        # Parcourir l'historique complet (pagination YouTube côté channel_audit)
        # afin que les suggestions ne soient pas limitées aux 50 dernières vidéos.
        audit = auditer_chaine(audit_channel_id, max_videos=5000)
        if not audit:
            return False
        sauvegarder_audit(audit_channel_id, audit)
        return True
    except Exception:
        return False


def _titre_fort_de_secours(type_contenu, mots_gagnants, titres_exclus):
    """Construit un titre distinct quand le LLM est absent ou trop générique."""
    mot = (mots_gagnants or ["foi"])[len(titres_exclus or []) % max(1, len(mots_gagnants or ["foi"]))]
    mot_norm = _normaliser_titre(mot)
    modeles_priere = {
        "peur": [
            "Quand la peur serre ton cœur, prie avec foi",
            "Seigneur, délivre mon cœur de la peur",
            "Face à la peur, que ta paix me garde",
        ],
        "dormir": [
            "Avant de dormir, confie ta nuit au Seigneur",
            "Une prière pour dormir sous la paix de Dieu",
            "Seigneur, veille sur ma nuit et mon sommeil",
        ],
        "psaume": [
            "Le Psaume qui relève ton cœur dans l’épreuve",
            "Prie ce Psaume quand ton âme cherche la paix",
            "Un Psaume de confiance pour ne plus marcher seul",
        ],
        "seigneur": [
            "Seigneur, prends ma main dans cette épreuve",
            "Seigneur, renouvelle ma force aujourd’hui",
            "Seigneur, fais entrer ta paix dans ma maison",
        ],
        "presence": [
            "Que la présence de Dieu apaise ton cœur",
            "Reste dans la présence de Dieu quand tout tremble",
            "La présence de Dieu est plus proche que ta douleur",
        ],
    }
    modeles = modeles_priere.get(mot_norm, [
        f"Quand ton cœur est lourd, avance avec {mot}",
        f"Une prière de foi pour retrouver {mot}",
        f"Dieu ouvre un chemin de paix et de {mot}",
    ])
    seed = int(hashlib.sha256((mot_norm + "|" + "|".join(sorted(_normaliser_titre(t) for t in titres_exclus or []))).encode("utf-8")).hexdigest()[:8], 16)
    for offset in range(len(modeles)):
        proposition = modeles[(seed + offset) % len(modeles)]
        if not _titre_est_trop_proche(proposition, titres_exclus):
            return proposition
    # Le suffixe est sémantique, jamais une date ou un numéro.
    return f"{modeles[seed % len(modeles)]} — une parole d’espérance"


def _finaliser_suggestion_titre(suggestion, type_contenu, mots_gagnants, titres_exclus):
    """Nettoie, rend unique et enrichit le titre avant toute génération/upload."""
    suggestion = _nettoyer_suggestion(suggestion)
    titre = str(suggestion.get("titre", "")).strip()
    normalise = _normaliser_titre(titre)
    interdit = normalise in _TITRES_GENERIQUES or any(
        marqueur in normalise for marqueur in (" du jour", "meditation guidee", "nouvelle video")
    )
    # Un titre reçu de l'IA peut être bien écrit mais ne pas exploiter les
    # apprentissages de la chaîne. Dans ce cas, le modèle de secours est plus
    # honnête et plus précis qu'une formule générique.
    mots_norm = {_normaliser_titre(mot) for mot in mots_gagnants}
    contient_mot_gagnant = not mots_norm or any(mot in normalise.split() for mot in mots_norm)
    if interdit or len(normalise.split()) < 4 or _titre_est_trop_proche(titre, titres_exclus) or not contient_mot_gagnant:
        titre = _titre_fort_de_secours(type_contenu, mots_gagnants, titres_exclus)
    suggestion["titre"] = titre[:100].strip(" .,:;-_")
    mots = [str(m).strip() for m in suggestion.get("mots_cles", []) if str(m).strip()]
    for mot in mots_gagnants:
        if mot.lower() not in {item.lower() for item in mots}:
            mots.append(mot)
    suggestion["mots_cles"] = mots[:8]
    return suggestion


def _titre_fallback(type_contenu="priere"):
    """Titre propre et sans date, qui varie doucement d'un jour a l'autre."""
    jour = datetime.now().timetuple().tm_yday
    if type_contenu and type_contenu != "priere":
        return f"{type_contenu.capitalize()} du jour avec foi et esperance"
    return _TITRES_FALLBACK[jour % len(_TITRES_FALLBACK)]


def _description_fallback(type_contenu="priere"):
    jour = datetime.now().timetuple().tm_yday
    return _DESCRIPTIONS_FALLBACK[jour % len(_DESCRIPTIONS_FALLBACK)]


def _nettoyer_suggestion(suggestion):
    """Purge dates, 'automatique', 'profil', 'genere', 'IA' des titres/descriptions
    pour que rien ne fuite dans le script ou le titre de la video."""
    if not isinstance(suggestion, dict):
        return suggestion
    import re as _re2
    _pat_balises = _re2.compile(
        r"(?i)(\bdu ?\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?\b|\bdu \d{1,2} \w+ \d{4}\b|\ble \d{1,2} \w+ \d{4}\b|"
        r"\bautomatique(?:ment)?\b|\bg[eé]n[eé]r[eé]e?(?: automatiquement)?\b|\bprofil\b|\bIA\b|\bgénération\b|\bgénérée par\b|"
        r"^\s*(contenu|vidéo|video|short)\s*[:\-]?\s*)"
    )
    for champ in ("titre", "description", "raison"):
        if champ in suggestion and isinstance(suggestion[champ], str):
            suggestion[champ] = _pat_balises.sub("", suggestion[champ])
            suggestion[champ] = _re2.sub(r"\s{2,}", " ", suggestion[champ]).strip(" .,:;-_")
    return suggestion


def _charger_lecons_audit(channel_id=""):
    """
    Charge les lecons de l'audit le plus recent de la chaine cible :
    duree optimale, mots gagnants, meilleure video, plan de rythme.

    Returns:
        str: texte des lecons ("" si aucun audit)
    """
    from core import paths
    try:
        _, audit = _trouver_audit_recent(channel_id)
        if not audit:
            return ""
    except Exception:
        return ""

    lignes = []
    patterns = audit.get("patterns", {})
    motifs = patterns.get("motifs_gagnants", [])[:5]
    if motifs:
        lignes.append("- Mots qui marchent dans tes titres : " +
                      ", ".join(m.get("mot", "") for m in motifs))
    duree = patterns.get("duree_optimale") or patterns.get("duree_top")
    if duree:
        lignes.append(f"- Duree qui marche le mieux : ~{duree} minutes")
    meilleure = audit.get("meilleure")
    if meilleure and meilleure.get("titre"):
        lignes.append(f"- Ta meilleure video : '{meilleure['titre'][:60]}' "
                      f"({meilleure.get('vues', 0)} vues) — inspire-toi de ce theme")
    # Plan de rythme
    plan = audit.get("plan_rythme")
    if plan and plan.get("a_reproduire"):
        for v in plan["a_reproduire"][:2]:
            if v.get("titre"):
                lignes.append(f"- Video a reproduire : '{v['titre'][:55]}'")
    # Recommandations
    for r in audit.get("recommandations", [])[:2]:
        if r.get("titre"):
            lignes.append(f"- Conseil : {r['titre']}")

    return "\n".join(lignes)


def _charger_besoins_commentaires(channel_id=""):
    """
    Charge les besoins des spectateurs depuis l'analyse des commentaires
    (modules/youtube_analyzer/comment_analyzer.py -> data/audits/comments_analysis.json).
    """
    from core import paths
    analysis_file = paths.DATA_DIR / "data" / "audits" / "comments_analysis.json"
    if not analysis_file.exists():
        return ""
    try:
        with open(analysis_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return ""

    stored_channel = str(
        data.get("channel_id")
        or (data.get("chaine") or {}).get("id")
        or (data.get("chaine_cible") or {}).get("channel_id")
        or ""
    ).strip()
    # Sans preuve que l'analyse vient de la chaîne choisie, ne pas injecter
    # les demandes d'une autre audience dans ce script.
    if channel_id and stored_channel != str(channel_id):
        return ""
    analyse = data.get("analyse", {})
    # Contexte éditorial anonymisé : les besoins influencent le sujet et le
    # ton, mais les noms et prières brutes des abonnés ne sont jamais injectés
    # dans le prompt de génération.
    lignes = ["\nBESOINS AGRÉGÉS DES SPECTATEURS (tendances anonymisées):"]
    besoins = analyse.get("besoins", [])[:5]
    if besoins:
        lignes.append("- " + ", ".join(f"{b['theme']} ({b['nb']})" for b in besoins))
    else:
        lignes.append("- (peu de besoins detectes)")

    # Les mots bruts et résumés libres peuvent révéler des noms ou des détails
    # personnels; seul le tableau de besoins agrégés va au planificateur.
    return "\n".join(lignes)


def analyser_performances_profil(profil_id="prayer"):
    """
    Analyse les performances des contenus produits pour un profil.
    Croise les stats YouTube (si configure) avec les projets.
    """
    config = _lire_config()
    results = {
        "total_projets": 0,
        "termines": 0,
        "en_cours": 0,
        "duree_moyenne": 0,
        "youtube_disponible": False,
        "suggestions": []
    }

    # Stats des projets
    projects_path = Path(__file__).parent.parent.parent / "projects"
    durees = []
    if projects_path.exists():
        for p in projects_path.iterdir():
            pjson = p / "project.json"
            if pjson.exists():
                try:
                    with open(pjson, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    results["total_projets"] += 1
                    etapes = data.get("etapes", {})
                    if etapes.get("video") == "termine":
                        results["termines"] += 1
                    else:
                        results["en_cours"] += 1
                    duree = data.get("meta", {}).get("duree_cible", 0)
                    if duree:
                        durees.append(duree)
                except:
                    pass

    if durees:
        results["duree_moyenne"] = sum(durees) / len(durees)

    # Verifier YouTube
    if config.get("youtube_api_key"):
        results["youtube_disponible"] = True

    # Generer des suggestions
    if results["en_cours"] > results["termines"]:
        results["suggestions"].append(
            f"{results['en_cours']} projets en cours — termine les d'abord"
        )
    else:
        results["suggestions"].append(
            "Tu peux lancer la production automatique d'un nouveau contenu"
        )

    return results
