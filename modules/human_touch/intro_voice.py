# -*- coding: utf-8 -*-
"""
intro_voice.py — Touche humaine : voix reelle pour les introductions

Permet d'ajouter la voix de l'utilisateur (enregistree au micro) en debut
de chaque video, pour apporter une valeur humaine reelle et ne pas etre
penalise par YouTube (contenu sans valeur ajoutee / IA pure).

Flux :
  1. L'utilisateur active l'option "touche humaine"
  2. Le systeme genere un TEXTE D'INTRO (modifiable dans l'interface)
  3. L'utilisateur enregistre sa voix au micro (avec indicateur de niveau DB)
  4. L'enregistrement est sauvegarde dans data/human_touch/
  5. Le pipeline ajoute automatiquement l'intro en debut de video

NOUVEAU : Integration avec intro_library (CRUD + Picker + Learning)
- 3 modes: human_selected | ai_generated | none
- Statuts: APPROVED, REJECTED, EDITED, ARCHIVED
"""

import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent
    while not (_rac / "core" / "paths.py").exists() and _rac.parent != _rac:
        _rac = _rac.parent
    sys.path.insert(0, str(_rac))
    from core import paths
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

CONFIG_PATH = Path(__file__).parent.parent.parent / "config.json"
HUMAN_TOUCH_DIR = Path(__file__).parent.parent.parent / "data" / "human_touch"
DEFAUT_ACTIF = False
DEFAUT_DUREE = 30  # secondes
DEFAUT_MODE = "ai_generated"  # "human_selected" | "ai_generated" | "libre" | "none"
MODES_AUTORISES = ("human_selected", "ai_generated", "libre", "none")

# Import de la nouvelle librairie d'intros
try:
    from modules.human_touch.intro_library import (
        creer_intro,
        get_intro,
        get_intro_by_id,
        lister_intros,
        changer_status,
        lier_intro_au_projet,
        CONTEXTES_AUTORISES,
        get_intro_pour_projet as lib_get_intro_pour_projet
    )
except ImportError:
    pass


def log(msg):
    print(f"[HUMAN-TOUCH] {msg}")


def _lire_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return {}


def _ecrire_config(config):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


def get_parametres():
    """Retourne la config de la touche humaine."""
    config = _lire_config()
    ht = config.get("human_touch", {})
    return {
        "actif": ht.get("actif", DEFAUT_ACTIF),
        "duree_intro_secondes": ht.get("duree_intro_secondes", DEFAUT_DUREE),
        "mode": ht.get("mode", DEFAUT_MODE),
        "dossier": str(HUMAN_TOUCH_DIR),
        "nb_enregistrements": len(lister_enregistrements()),
        "config_globale": config
    }


def activer(actif):
    """Active/desactive la touche humaine dans la config."""
    config = _lire_config()
    ht = config.get("human_touch", {})
    ht["actif"] = bool(actif)
    ht["modifie_le"] = datetime.now().isoformat()
    config["human_touch"] = ht
    _ecrire_config(config)
    return {"ok": True, "actif": bool(actif)}


def set_duree(duree_secondes):
    """Regle la duree cible de l'intro."""
    config = _lire_config()
    ht = config.get("human_touch", {})
    ht["duree_intro_secondes"] = max(10, int(duree_secondes))
    config["human_touch"] = ht
    _ecrire_config(config)
    return {"ok": True, "duree_intro_secondes": ht["duree_intro_secondes"]}


def set_mode(mode):
    """
    Regle le mode de la touche humaine.

    mode="human_selected" : l'utilisateur selectionne une intro existante de la bibliotheque (APPROVED).
    mode="ai_generated"   : l'IA ecrit un texte d'intro que l'utilisateur lit a voix haute.
    mode="libre"          : PAS de texte genere — l'utilisateur improvise librement au micro,
                            et la video commence directement (l'IA ne cree aucune intro).
    mode="none"           : Pas d'intro du tout — video commence directement.
    """
    if mode == "ia":
        mode = "ai_generated"
    if mode not in MODES_AUTORISES:
        return {"ok": False, "erreur": f"Mode invalide: {mode}. Autorises: {MODES_AUTORISES}"}
    config = _lire_config()
    ht = config.get("human_touch", {})
    ht["mode"] = mode
    ht["modifie_le"] = datetime.now().isoformat()
    config["human_touch"] = ht
    _ecrire_config(config)
    return {"ok": True, "mode": mode}


# ---------------------------------------------------------------
# Generation du texte d'intro (via Ollama + regles du profil)
# ---------------------------------------------------------------

def _charger_regles_profil(profil_id):
    """Charge les regles de redaction du profil actif (pour le ton de l'intro)."""
    try:
        from core.profiles.profile_manager import get_manager
        profil = get_manager().charger(profil_id)
        if profil and isinstance(profil, dict):
            regles = profil.get("regles_redaction") or profil.get("regles") or []
            return "\n".join(f"- {r}" if isinstance(r, str) else str(r) for r in regles[:15])
    except Exception:
        try:
            from core.profiles.profile_manager import get_manager
            profil = get_manager().charger_profil_actif()
            if profil and isinstance(profil, dict):
                regles = profil.get("regles_redaction") or profil.get("regles") or []
                return "\n".join(f"- {r}" if isinstance(r, str) else str(r) for r in regles[:15])
        except Exception as e:
            log(f"Regles profil indisponibles: {e}")
    return ""


def sauvegarder_texte_intro(projet_nom, texte):
    """
    Sauvegarde le texte d'intro attendu pour un projet (genere par le pipeline).
    L'UI le retrouve ensuite pour pre-remplir le casier modifiable.

    Returns:
        bool: True si sauvegarde reussie
    """
    try:
        if not projet_nom or not texte:
            return False
        dossier = _dossier_enregistrement(projet_nom)
        (dossier / "texte_attendu.txt").write_text(texte, encoding="utf-8")
        return True
    except Exception as e:
        log(f"Erreur sauvegarde texte attendu: {e}")
        return False


def get_texte_attendu(projet_nom=""):
    """Recupere le texte d'intro deja genere par le pipeline pour un projet."""
    if not projet_nom:
        return ""
    dossier = HUMAN_TOUCH_DIR / "projets" / projet_nom
    f = dossier / "texte_attendu.txt"
    if f.exists():
        try:
            return f.read_text(encoding="utf-8").strip()
        except Exception:
            pass
    return ""


def generer_intro(sujet, profil_id="prayer", duree_secondes=None, projet_nom=None):
    """
    Genere un texte d'intro court a lire a voix haute.

    Si un texte a deja ete genere par le pipeline pour ce projet
    (texte_attendu.txt), il est renvoye tel quel (pre-remplissage du casier).

    Returns:
        dict: {"ok": bool, "texte": str, "modele": str, "erreur": str}
    """
    # Texte deja genere par le pipeline pour ce projet -> pas de re-generation
    texte_attendu = get_texte_attendu(projet_nom)
    if texte_attendu:
        return {
            "ok": True,
            "texte": texte_attendu,
            "modele": "pipeline",
            "duree_secondes": duree_secondes or get_parametres()["duree_intro_secondes"],
            "origine": "pipeline"
        }

    if duree_secondes is None:
        duree_secondes = get_parametres()["duree_intro_secondes"]

    nb_mots = max(25, int(duree_secondes * 130 / 60))

    regles = _charger_regles_profil(profil_id)
    prompt = f"""
Tu es un assistant qui ecrit des INTRODUCTIONS ORALES courtes pour des videos YouTube.
C'est la voix reelle du createur qui va lire ce texte. Il doit etre naturel, chaleureux,
authentique et parler directement au spectateur ("vous", "tu" selon le ton).

Le sujet de la video : "{sujet}"

Regles d'ecriture du profil (a respecter) :
{regles or "Ton doux et spirituel."}

Contraintes :
- Environ {nb_mots} mots ({duree_secondes} secondes de lecture a voix haute).
- Niveau : oral, facile a lire, phrases courtes.
- Accroche forte dans la premiere phrase.
- Se termine en annoncant le contenu de la video.
- PAS de titre de video, PAS de hashtags, PAS de note "intro".

Ecris uniquement le texte de l'intro, sans commentaire.
"""

    try:
        from modules.brain.generate_script import appeler_ollama
        texte, modele = appeler_ollama(prompt, modele="mistral", temperature=0.8,
                                       max_tokens=min(4096, max(768, int(nb_mots * 2.2 + 256))))
        texte = texte.strip().strip('"')
        return {"ok": True, "texte": texte, "modele": modele, "duree_secondes": duree_secondes}
    except Exception as e:
        # Fallback : intro basique
        texte = (
            f"Bonjour et bienvenue sur la chaîne. Aujourd'hui, nous allons "
            f"{sujet[:80].lower()}. Prenez un moment de calme, et laissez-vous porter. "
            f"Commençons."
        )
        return {"ok": True, "texte": texte, "modele": "fallback", "duree_secondes": duree_secondes, "erreur_fallback": str(e)}


# ---------------------------------------------------------------
# Enregistrements
# ---------------------------------------------------------------

def _dossier_enregistrement(projet_nom=""):
    if projet_nom:
        d = HUMAN_TOUCH_DIR / "projets" / projet_nom
    else:
        d = HUMAN_TOUCH_DIR / "generiques"
    d.mkdir(parents=True, exist_ok=True)
    return d


def sauvegarder_enregistrement(fichier_temporaire, ext="webm", projet_nom="", texte_intro=""):
    """
    Sauvegarde un enregistrement vocal uploade depuis le navigateur.

    Args:
        fichier_temporaire: chemin du fichier temporaire (UploadFile)
        ext: extension (webm, ogg, wav, mp3...)
        projet_nom: si vide, enregistrement generique (reutilisable)
        texte_intro: le texte lu (pour reference)

    Returns:
        dict: {"ok": bool, "chemin": str, "message": str}
    """
    try:
        texte_intro = str(texte_intro or "").strip()
        if not texte_intro:
            return {
                "ok": False,
                "message": (
                    "Colle la transcription exacte de l'introduction avant de la sauvegarder. "
                    "Elle est obligatoire pour créer les sous-titres."
                ),
            }
        dossier = _dossier_enregistrement(projet_nom)
        horodatage = datetime.now().strftime("%Y%m%d_%H%M%S")
        nom = f"intro_{horodatage}.{ext}"
        chemin = dossier / nom
        with open(fichier_temporaire, "rb") as src, open(chemin, "wb") as dst:
            dst.write(src.read())

        # Sauvegarder aussi le texte lu pour reference
        if texte_intro:
            (dossier / f"intro_{horodatage}_texte.txt").write_text(texte_intro, encoding="utf-8")

        # Mettre a jour le "intro courant" (utilise par le pipeline)
        _mettre_a_jour_intro_courant(dossier, nom, texte_intro, projet_nom)

        # Le formulaire d'enregistrement historique et le sélecteur Edition
        # utilisaient deux stockages différents. Tout audio que l'utilisateur
        # vient explicitement de sauvegarder devient désormais une entrée de
        # bibliothèque approuvée et immédiatement sélectionnable.
        intro_id = ""
        try:
            intro_id = creer_intro(
                nom=(f"Introduction — {projet_nom}" if projet_nom else
                     f"Introduction personnelle {datetime.now().strftime('%d/%m/%Y %H:%M')}"),
                contextes=list(CONTEXTES_AUTORISES),
                audio_path=str(chemin),
                transcription=texte_intro,
                description="Enregistrement créé dans Touche humaine",
                type_intro="human_selected",
                voice="user",
                duree_secondes=round(_duree_audio(_trouver_ffmpeg(), str(chemin))),
            )
            changer_status(intro_id, "APPROVED")
            if projet_nom:
                lier_intro_au_projet(intro_id, projet_nom)
        except Exception as library_error:
            # L'audio reste sauvegardé même si les métadonnées échouent, mais
            # l'erreur est rendue visible au lieu de créer une intro fantôme.
            log(f"Enregistrement sauvegardé, inscription bibliothèque échouée: {library_error}")

        return {
            "ok": True,
            "chemin": str(chemin),
            "intro_id": intro_id,
            "status": "APPROVED" if intro_id else "LEGACY_ONLY",
            "message": f"Enregistrement sauvegarde ({nom})"
        }
    except Exception as e:
        return {"ok": False, "message": str(e)}


def _mettre_a_jour_intro_courant(dossier, nom_fichier, texte_intro, projet_nom):
    """Enregistre le pointeur vers l'intro a utiliser pour ce projet."""
    if not projet_nom:
        return
    try:
        data = {
            "projet": projet_nom,
            "fichier": nom_fichier,
            "texte": texte_intro,
            "modifie_le": datetime.now().isoformat()
        }
        (dossier / "courant.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def lister_enregistrements(projet_nom=""):
    """Liste les enregistrements (generiques ou d'un projet)."""
    if projet_nom:
        d = HUMAN_TOUCH_DIR / "projets" / projet_nom
    else:
        d = HUMAN_TOUCH_DIR / "generiques"

    if not d.exists():
        return []

    ext_audio = {".webm", ".ogg", ".wav", ".mp3", ".m4a", ".opus"}
    resultats = []
    for f in sorted(d.glob("intro_*"), reverse=True):
        if f.suffix.lower() not in ext_audio:
            continue
        taille_kb = round(f.stat().st_size / 1024, 1)
        resultats.append({
            "fichier": f.name,
            "chemin": str(f),
            "taille_kb": taille_kb,
            "modifie_le": datetime.fromtimestamp(f.stat().st_mtime).isoformat()
        })
    return resultats


def migrer_enregistrements_generiques_vers_bibliotheque():
    """Rend les anciens enregistrements génériques visibles dans Edition.

    Idempotent : le chemin audio absolu sert de clé et empêche tout doublon à
    chaque chargement de la liste.
    """
    try:
        existants = {
            str(Path(i.get("audio_path", "")).resolve()).lower()
            for i in lister_intros(limite=10000) if i.get("audio_path")
        }
        ajoutes = []
        for enregistrement in lister_enregistrements():
            audio = Path(enregistrement["chemin"]).resolve()
            if str(audio).lower() in existants:
                continue
            intro_id = creer_intro(
                nom=f"Introduction personnelle {enregistrement.get('modifie_le', '')[:16].replace('T', ' ')}",
                contextes=list(CONTEXTES_AUTORISES),
                audio_path=str(audio),
                transcription="Introduction libre enregistrée par l'utilisateur.",
                description="Ancien enregistrement importé automatiquement",
                type_intro="human_selected",
                voice="user",
                duree_secondes=0,
            )
            changer_status(intro_id, "APPROVED")
            ajoutes.append(intro_id)
            existants.add(str(audio).lower())
        return ajoutes
    except Exception as exc:
        log(f"Migration bibliothèque impossible: {exc}")
        return []


def get_intro_projet(projet_nom):
    """
    Recupere l'intro enregistree pour un projet (texte + audio).

    NOUVEAU : Cherche d'abord dans intro_library (projet_source), puis fallback ancien systeme.

    Returns:
        dict: {"ok": bool, "texte": str, "audio": str (chemin), "message": str}
    """
    # 1. Chercher dans la nouvelle librairie (projet_source)
    try:
        intro_lib = lib_get_intro_pour_projet(projet_nom)
        if intro_lib:
            audio = intro_lib.get("audio_path", "")
            if audio and Path(audio).exists():
                return {
                    "ok": True,
                    "texte": intro_lib.get("transcription", ""),
                    "audio": audio,
                    "fichier": Path(audio).name,
                    "intro_id": intro_lib.get("id", ""),
                    "status": intro_lib.get("status", ""),
                    "source": "library"
                }
    except Exception:
        pass

    # 2. Fallback: ancien systeme (courant.json)
    dossier = HUMAN_TOUCH_DIR / "projets" / projet_nom
    courant = dossier / "courant.json"
    if courant.exists():
        try:
            data = json.loads(courant.read_text(encoding="utf-8"))
            audio_path = dossier / data.get("fichier", "")
            if audio_path.exists():
                return {
                    "ok": True,
                    "texte": data.get("texte", ""),
                    "audio": str(audio_path),
                    "fichier": data.get("fichier", ""),
                    "source": "legacy"
                }
        except Exception:
            pass

    # Fallback : dernier audio du dossier
    enr = lister_enregistrements(projet_nom)
    if enr:
        return {
            "ok": True,
            "texte": "",
            "audio": enr[0]["chemin"],
            "fichier": enr[0]["fichier"],
            "source": "legacy_audio"
        }
    return {"ok": False, "texte": "", "audio": "", "message": "Aucune intro enregistree pour ce projet"}


# ---------------------------------------------------------------
# Fusion dans la video (ffmpeg)
# ---------------------------------------------------------------

def _trouver_ffmpeg():
    """Trouve l'executable ffmpeg (chemin connu ou PATH)."""
    candidats = [
        str(paths.FFMPEG),
    ]
    for c in candidats:
        if Path(c).exists():
            return c
    try:
        import shutil
        return shutil.which("ffmpeg") or "ffmpeg"
    except:
        return "ffmpeg"


def _duree_audio(ffmpeg, chemin):
    """Duree d'un fichier audio via ffmpeg (secondes)."""
    try:
        r = subprocess.run([ffmpeg, "-i", chemin], capture_output=True, text=True)
        for line in r.stderr.split("\n"):
            if "Duration" in line:
                t = line.strip().split("Duration:")[1].split(",")[0].strip()
                h, m, s = t.split(":")
                return float(h) * 3600 + float(m) * 60 + float(s)
    except Exception:
        pass
    return 0


def _choisir_musique_fond():
    """Premier mp3/wav de la bibliotheque musique (resolue par paths.py)."""
    mp = paths.MUSIC_DIR
    if mp.exists():
        fichiers = sorted(list(mp.glob("*.mp3")) + list(mp.glob("*.wav")))
        if fichiers:
            return str(fichiers[0])
    return None


_SRT_TIME_RE = re.compile(
    r"(?P<start>\d{2}:\d{2}:\d{2},\d{3})\s*-->\s*"
    r"(?P<end>\d{2}:\d{2}:\d{2},\d{3})"
)
_TRANSCRIPTIONS_FACTICES = {
    "introduction libre enregistrée par l'utilisateur.",
    "introduction libre enregistree par l'utilisateur.",
}


def _transcription_utilisable(texte):
    texte = str(texte or "").strip()
    return bool(texte) and texte.lower() not in _TRANSCRIPTIONS_FACTICES


def _srt_timestamp(secondes):
    millisecondes = max(0, round(float(secondes) * 1000))
    heures, millisecondes = divmod(millisecondes, 3_600_000)
    minutes, millisecondes = divmod(millisecondes, 60_000)
    secondes, millisecondes = divmod(millisecondes, 1000)
    return f"{heures:02d}:{minutes:02d}:{secondes:02d},{millisecondes:03d}"


def _srt_secondes(timestamp):
    heures, minutes, reste = timestamp.split(":")
    secondes, millisecondes = reste.split(",")
    return (
        int(heures) * 3600 + int(minutes) * 60 + int(secondes)
        + int(millisecondes) / 1000
    )


def _ecrire_texte_atomique(chemin, contenu):
    chemin = Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    temporaire = chemin.with_suffix(chemin.suffix + ".tmp")
    temporaire.write_text(contenu, encoding="utf-8")
    temporaire.replace(chemin)


def _decouper_transcription(texte, max_caracteres=74):
    """Découpe une transcription en blocs courts sans casser les phrases."""
    texte = re.sub(r"\s+", " ", str(texte or "")).strip()
    if not texte:
        return []
    phrases = re.split(r"(?<=[.!?…])\s+", texte)
    blocs = []
    for phrase in phrases:
        mots = phrase.split()
        courant = []
        for mot in mots:
            candidat = " ".join(courant + [mot])
            if courant and len(candidat) > max_caracteres:
                blocs.append(" ".join(courant))
                courant = [mot]
            else:
                courant.append(mot)
        if courant:
            blocs.append(" ".join(courant))
    return blocs


def creer_srt_intro(transcription, duree_secondes, output_path):
    """Crée des sous-titres lisibles répartis sur la durée de l'introduction."""
    if not _transcription_utilisable(transcription):
        raise ValueError("La transcription exacte de l'introduction est requise")
    duree = float(duree_secondes or 0)
    if duree <= 0.5:
        raise ValueError("Durée d'introduction invalide pour les sous-titres")
    blocs = _decouper_transcription(transcription)
    if not blocs:
        raise ValueError("La transcription ne contient aucun texte utilisable")

    debut = min(0.25, duree * 0.05)
    fin_disponible = max(debut + 0.25, duree - 0.20)
    espacement = min(0.12, max(0.02, duree / max(1, len(blocs)) * 0.04))
    duree_parole = max(0.25, fin_disponible - debut - espacement * (len(blocs) - 1))
    poids = [max(1, len(re.findall(r"\w+", bloc))) for bloc in blocs]
    poids_total = sum(poids)
    curseur = debut
    lignes = []
    for index, (bloc, poids_bloc) in enumerate(zip(blocs, poids), start=1):
        duree_bloc = duree_parole * poids_bloc / poids_total
        fin_bloc = fin_disponible if index == len(blocs) else min(fin_disponible, curseur + duree_bloc)
        texte_affiche = "\n".join(textwrap.wrap(
            bloc, width=42, break_long_words=False, break_on_hyphens=False
        ))
        lignes.extend([
            str(index),
            f"{_srt_timestamp(curseur)} --> {_srt_timestamp(fin_bloc)}",
            texte_affiche,
            "",
        ])
        curseur = fin_bloc + espacement
    _ecrire_texte_atomique(output_path, "\n".join(lignes).rstrip() + "\n")
    return str(output_path)


def fusionner_srt_intro(intro_srt, principal_srt, output_srt, intro_duree, main_start_seconds=0.0):
    """Préfixe le SRT principal par l'intro et recalcule tous les numéros/timings."""
    intro_srt = Path(intro_srt)
    principal_srt = Path(principal_srt)
    if not intro_srt.is_file() or not principal_srt.is_file():
        return False
    blocs_intro = re.split(r"\r?\n\s*\r?\n", intro_srt.read_text(encoding="utf-8-sig").strip())
    blocs_principaux = re.split(
        r"\r?\n\s*\r?\n", principal_srt.read_text(encoding="utf-8-sig").strip()
    )
    resultat = []
    for bloc in blocs_intro:
        if _SRT_TIME_RE.search(bloc):
            resultat.append(bloc)

    depart_principal = max(0.0, float(main_start_seconds or 0.0))
    decalage = float(intro_duree) - depart_principal
    for bloc in blocs_principaux:
        match = _SRT_TIME_RE.search(bloc)
        if not match:
            continue
        debut_original = _srt_secondes(match.group("start"))
        fin_originale = _srt_secondes(match.group("end"))
        if fin_originale <= depart_principal:
            continue
        nouveau_debut = max(float(intro_duree), debut_original + decalage)
        nouvelle_fin = max(nouveau_debut + 0.001, fin_originale + decalage)
        resultat.append(_SRT_TIME_RE.sub(
            f"{_srt_timestamp(nouveau_debut)} --> {_srt_timestamp(nouvelle_fin)}",
            bloc,
            count=1,
        ))

    renumerotes = []
    for index, bloc in enumerate(resultat, start=1):
        lignes = bloc.splitlines()
        if lignes and lignes[0].strip().isdigit():
            lignes[0] = str(index)
        else:
            lignes.insert(0, str(index))
        renumerotes.append("\n".join(lignes))
    _ecrire_texte_atomique(output_srt, "\n\n".join(renumerotes).rstrip() + "\n")
    return True


def fusionner_intro(
    video_path,
    intro_path,
    output_path,
    main_start_seconds=0.0,
    intro_text="",
    intro_srt_path=None,
):
    """
    Ajoute l'intro (voix reelle) en DEBUT de la video.

    La voix d'intro est traitee exactement comme les autres voix du projet :
    - volume de config (voice_volume)
    - normalisation loudnorm (meme niveau master que le pipeline video)
    - musique de fond (music_volume) mixee en dessous
    La première frame utile de la vidéo est affichée pendant l'intro, puis la
    vidéo principale démarre. ``main_start_seconds`` permet de retirer une
    ancienne introduction déjà narrée sans désynchroniser l'audio.

    Returns:
        dict: {"ok": bool, "message": str}
    """
    if not Path(video_path).exists():
        return {"ok": False, "message": f"Video introuvable: {video_path}"}
    if not Path(intro_path).exists():
        return {"ok": False, "message": f"Intro introuvable: {intro_path}"}

    ffmpeg = _trouver_ffmpeg()
    intro_duree = _duree_audio(ffmpeg, intro_path)
    if intro_duree <= 0:
        return {"ok": False, "message": "Duree de l'intro illisible"}

    config = _lire_config()
    voice_vol = float(config.get("voice_volume", 1.0))
    music_vol = float(config.get("music_volume", 0.15))
    musique = _choisir_musique_fond()
    if musique:
        log(f"  Intro: musique de fond utilisee: {Path(musique).name} (vol {music_vol})")

    # Voix d'intro -> volume config + loudnorm (meme cible master que le reste)
    voix_filtre = f"[0:a]volume={voice_vol:.1f},loudnorm=I=-14:TP=-1.5:LRA=11[av]"
    try:
        main_start = max(0.0, float(main_start_seconds or 0.0))
    except (TypeError, ValueError):
        main_start = 0.0
    frame_duration = 0.04
    pad_duration = max(0.0, intro_duree - frame_duration)
    intro_video_filter = (
        f"[1:v]trim=start={main_start:.3f}:duration={frame_duration:.3f},"
        f"setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={pad_duration:.3f}"
    )
    srt_genere = ""
    if _transcription_utilisable(intro_text):
        chemin_srt = Path(intro_srt_path) if intro_srt_path else Path(output_path).with_suffix(".intro.srt")
        creer_srt_intro(intro_text, intro_duree, chemin_srt)
        srt_genere = str(chemin_srt)
        srt_ffmpeg = chemin_srt.resolve().as_posix().replace(":", r"\:").replace("'", r"\'")
        intro_video_filter += (
            f",subtitles='{srt_ffmpeg}':"
            "force_style='FontName=Arial,FontSize=25,PrimaryColour=&H00FFFFFF&,"
            "OutlineColour=&H00000000&,Outline=2,Shadow=1,Alignment=2,MarginV=70,BorderStyle=1'"
        )
        log(f"  Sous-titres de l'intro créés: {chemin_srt.name}")
    else:
        log("  Intro sans transcription exacte: sous-titres d'intro ignorés")
    video_filter = (
        f"{intro_video_filter}[vi];"
        f"[1:v]trim=start={main_start:.3f},setpts=PTS-STARTPTS[vmain];"
        f"[vi][vmain]concat=n=2:v=1:a=0[vout]"
    )
    main_audio_filter = (
        f"[1:a]atrim=start={main_start:.3f},asetpts=PTS-STARTPTS,"
        f"aresample=48000:async=1[a1]"
    )

    if musique:
        # Intro avec musique de fond : voix traitee + musique (vol bas) -> amix
        cmd = [
            ffmpeg, "-y",
            "-i", intro_path,
            "-i", video_path,
            "-stream_loop", "-1", "-i", musique,
            "-filter_complex",
            f"{video_filter};"
            f"{voix_filtre};"
            f"[2:a]volume={music_vol:.2f}[am];"
            f"[av][am]amix=inputs=2:duration=first:dropout_transition=2,"
            f"atrim=0:{intro_duree:.3f},aresample=48000:async=1[a0];"
            f"{main_audio_filter};"
            f"[a0][a1]concat=n=2:v=0:a=1[aout]",
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "23",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            output_path
        ]
    else:
        # Sans musique : voix traitee puis concat avec la video
        cmd = [
            ffmpeg, "-y",
            "-i", intro_path,
            "-i", video_path,
            "-filter_complex",
            f"{video_filter};"
            f"{voix_filtre},atrim=0:{intro_duree:.3f},aresample=48000:async=1[a0];"
            f"{main_audio_filter};"
            f"[a0][a1]concat=n=2:v=0:a=1[aout]",
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "23",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            output_path
        ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=14400)
        if result.returncode != 0:
            return {"ok": False, "message": f"Erreur ffmpeg: {result.stderr[-300:]}"}
        return {
            "ok": True,
            "message": f"Intro ajoutee et traitee (master + musique) ({intro_duree:.1f}s)",
            "intro_duree": intro_duree,
            "intro_srt": srt_genere,
        }
    except Exception as e:
        return {"ok": False, "message": str(e)}


def statut():
    """Statut complet de la touche humaine."""
    params = get_parametres()
    enr_generiques = lister_enregistrements()
    intros_projets = []
    textes_en_attente = []  # textes generes par le pipeline, audio pas encore enregistre
    d_projets = HUMAN_TOUCH_DIR / "projets"
    if d_projets.exists():
        for p in sorted(d_projets.iterdir()):
            if p.is_dir():
                c = p / "courant.json"
                info = {"projet": p.name, "audio": None}
                if c.exists():
                    try:
                        d = json.loads(c.read_text(encoding="utf-8"))
                        info["audio"] = d.get("fichier")
                        info["texte"] = d.get("texte", "")
                    except:
                        pass
                intros_projets.append(info)

                # Texte genere par le pipeline mais pas encore enregistre ?
                if not info["audio"]:
                    f_texte = p / "texte_attendu.txt"
                    if f_texte.exists():
                        try:
                            textes_en_attente.append({
                                "projet": p.name,
                                "texte": f_texte.read_text(encoding="utf-8").strip()
                            })
                        except Exception:
                            pass

    return {
        "actif": params["actif"],
        "duree_intro_secondes": params["duree_intro_secondes"],
        "mode": params.get("mode", "ia"),
        "dossier": params["dossier"],
        "enregistrements_generiques": enr_generiques,
        "intros_projets": intros_projets,
        "textes_en_attente": textes_en_attente,
        "nb_total": len(enr_generiques) + len(intros_projets)
    }


if __name__ == "__main__":
    st = statut()
    print(json.dumps(st, ensure_ascii=False, indent=2))
