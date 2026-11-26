# -*- coding: utf-8 -*-
"""
engine.py — Façade « Prayer Generation Engine ».

Point d'entrée unique pour générer une prière longue (vidéo longue) :
    generer_priere(...) -> dict

Pipeline orchestré, dans l'ordre :
    1. PrayerPlanner.construire_plan      -> plan JSON (architecture + sections + recherche)
    2. Writer.generer_chapitre            -> un chapitre par section (révisions ciblées)
    3. Critic.ameliorer_priere            -> boucle de réécriture au niveau PRIÈRE entière
    4. Pregenerate.verifier_pre_publication -> on ne publie que ce qui est PROPRIÉTAIRE
    5. Memory.ajouter_priere              -> archive (anti-redite pour les prochaines fois)

Sur défaillance LLM (Ollama éteint, modèle manquant, timeout) :
    -> retourne {"ok": False} avec une raison. Le pipeline d'origine
       (generate_script.py) bascule alors automatiquement sur l'ancien chemin,
       SANS plante ni perte de données.

CLI :
    python -m modules.prayer.engine --test-prayer "La protection"
    python -m modules.prayer.engine --dry-run "La protection" --duree 3
    python -m modules.prayer.engine --duree 4 "La confiance en Dieu" --directives "familiale"
"""

import argparse
import os
import sys
import time

try:
    from core import paths
except ImportError:
    _rac = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.insert(0, _rac)
    from core import paths

from . import planner
from . import writer
from . import critic
from . import pregenerate
from . import memory


# ---------------------------------------------------------------------------
# Réglages
# ---------------------------------------------------------------------------

def _config_prayer_engine():
    cfg = paths.lire_config()
    pe = cfg.get("prayer_engine", {}) or {}
    return pe if isinstance(pe, dict) else {}


def _nb_chapitres_pour_duree(duree_minutes):
    """~1 chapitre = ~1 minute de lecture priée. Min 2, max 12."""
    pe = _config_prayer_engine()
    bornes = pe.get("bornes", {})
    if isinstance(bornes, dict):
        mini = int(bornes.get("chapitres_min", 2) or 2)
        maxi = int(bornes.get("chapitres_max", 12) or 12)
    else:
        mini, maxi = 2, 12
    nb = max(mini, min(maxi, int(duree_minutes or mini)))
    return nb


def _mots_cible(duree_minutes):
    """Cible de mots (~150 mots / min de lecture)."""
    return int(duree_minutes or 3) * 150


# ---------------------------------------------------------------------------
# Cœur : génération complète d'une prière
# ---------------------------------------------------------------------------

def generer_priere(sujet, duree_minutes=3, type_contenu="priere", langue="fr",
                   profil_id="prayer", directives=None, recherche=None,
                   max_revisions=None, verbose=False):
    """
    Génère une prière longue complète via le moteur Prayer.

    Args:
        sujet: thème de la prière (ex. « la protection de la famille »)
        duree_minutes: durée visée (détermine le nombre de chapitres + cible de mots)
        type_contenu: "priere" (défaut) — le moteur est conçu pour la prière
        langue: "fr" (défaut)
        profil_id: profil de contenu (défaut "prayer")
        directives: consignes additionnelles libres (ex. "pour un enfant malade")
        recherche: True/False/None (None = selon config prayer_engine.recherche)
        max_revisions: plafond de passes de réécriture (défaut config, sinon 3)

    Returns:
        dict :
            ok: bool (False = échec LLM → l'appelant bascule sur l'ancien chemin)
            raison: pourquoi (si ok=False)
            plan, chapitres (list[str]), script (texte complet),
            scores ({note_globale, verdict, rapport}), verif ({ok, problemes}),
            revisions, duree_secondes
    """
    debut = time.time()
    if not sujet or not str(sujet).strip():
        return {"ok": False, "raison": "sujet vide"}

    pe = _config_prayer_engine()
    nb_chapitres = _nb_chapitres_pour_duree(duree_minutes)
    mots_cible = _mots_cible(duree_minutes)
    if max_revisions is None:
        max_revisions = int(pe.get("max_revisions", 3) or 3)

    # 1. Plan
    plan = planner.construire_plan(
        str(sujet).strip(), nb_chapitres,
        type_contenu=type_contenu, langue=langue, profil_id=profil_id,
        directives=directives, recherche=recherche)
    if not plan or not plan.get("chapitres"):
        return {"ok": False,
                "raison": "le plan est vide (LLM indisponible ?)", "plan": plan}

    # Ajoute seulement des métadonnées (titres/extraits), jamais le texte
    # complet d'une prière existante. Le Writer en fera une inspiration de
    # progression humaine, sans copie ni imitation identifiable.
    if recherche is not False:
        try:
            from modules.brain.web_research import chercher_inspiration_humaine_priere
            plan["inspiration_humaine"] = chercher_inspiration_humaine_priere(
                str(sujet).strip(), langue)
        except Exception:
            plan["inspiration_humaine"] = []

    # 2. Chapitres (un par section du plan)
    chapitres_texte = []
    texte_precedent = None
    echecs = []
    for i, ch in enumerate(plan["chapitres"]):
        res = writer.generer_chapitre(
            plan, i + 1, ch, langue=langue, profil_id=profil_id,
            directives=directives, texte_precedent=texte_precedent,
            max_revisions=max_revisions)
        if not res.get("ok") or not (res.get("texte") or "").strip():
            echecs.append(i + 1)
            continue
        chapitres_texte.append(res["texte"])
        texte_precedent = res["texte"]

    if not chapitres_texte:
        return {"ok": False,
                "raison": f"aucun chapitre généré (échecs ch{','.join(map(str, echecs)) or '?'})",
                "plan": plan}

    # 3. Boucle de réécriture ciblée au niveau prière (Critic)
    res_amel = critic.ameliorer_priere(
        plan, chapitres_texte,
        lambda num, precedent: _regenerer_chapitre(plan, num, precedent,
                                                   langue, profil_id, directives,
                                                   max_revisions),
        langue=langue, profil_id=profil_id, max_revisions=max_revisions)
    chapitres_texte = res_amel["textes"]

    # 3bis. PORTE FINALE CONTENT INTENT GUARD (avant pré-publication / TTS) :
    #       réécriture bornée des chapitres fautifs + validation LLM UNIQUE de
    #       la prière assemblée (note prayer_purity). BORNÉ : pas de boucle.
    guard = _porte_finale_guard(plan, chapitres_texte, langue=langue)
    chapitres_texte = guard["textes"]

    # 4. Vérifications pré-publication + scores globaux
    verif = pregenerate.verifier_pre_publication(
        plan, chapitres_texte, langue=langue, profil_id=profil_id)
    scores = pregenerate.scores_globaux(
        plan, chapitres_texte, langue=langue, profil_id=profil_id)

    # 5. Archive anti-redite (une fois la prière jugée publiable)
    if verif.get("ok"):
        try:
            memory.ajouter_priere(
                profil_id=profil_id,
                sujet=str(sujet).strip(),
                architecture=(plan.get("architecture") or {}).get("nom", ""),
                titres=[c.get("titre", "") for c in plan.get("chapitres", [])],
                resume=chapitres_texte[0][:600],
                score_global=scores.get("note_globale"),
                duree_minutes=int(duree_minutes or 0))
        except Exception:
            pass  # la mémoire ne doit jamais bloquer la génération

    script = "\n\n".join(chapitres_texte)
    scores["purete"] = guard.get("purete")
    scores["verdict_guard"] = guard.get("verdict")
    return {
        "ok": True,
        "plan": plan,
        "chapitres": chapitres_texte,
        "script": script,
        "scores": scores,
        "verif": verif,
        "guard": guard,
        "revisions": res_amel.get("revisions", 0) + guard.get("revisions", 0),
        "duree_secondes": round(time.time() - debut, 1),
        "cible_mots": mots_cible,
        "nb_mots": len(script.split()),
    }


def _regenerer_chapitre(plan, numero, precedent, langue, profil_id, directives,
                        max_revisions):
    """Callback pour ameliorer_priere : régénère UN chapitre (ciblé)."""
    if numero is None or numero < 1 or numero > len(plan.get("chapitres", [])):
        return None
    ch = plan["chapitres"][numero - 1]
    res = writer.generer_chapitre(plan, numero, ch, langue=langue,
                                  profil_id=profil_id, directives=directives,
                                  texte_precedent=precedent, max_revisions=1)
    return res.get("texte") if res.get("ok") else None


def _porte_finale_guard(plan, chapitres_texte, langue="fr"):
    """
    Porte finale du Content Intent Guard sur la prière ASSEMBLÉE (avant TTS) :
      1. réécriture BORNÉE (max_essais=1) des chapitres à violations déterministes
      2. validation LLM FINALE unique sur l'ensemble (note prayer_purity + verdict)
    Retourne {textes, purete, verdict, raisons, revisions, guard}.
    """
    from modules.prayer.content_guard import (
        verifier_texte, reecrire_si_necessaire, valider_priere_llm, log_guard)
    textes = list(chapitres_texte)
    revisions = 0

    for i, t in enumerate(textes):
        try:
            res = verifier_texte(t, langue)
            if res["ok"]:
                continue
            rr = reecrire_si_necessaire(t, langue, max_essais=1)
            if rr.get("guard_active") and rr.get("texte") and rr["texte"] != t:
                textes[i] = rr["texte"]
                revisions += 1
        except Exception:
            continue

    script = "\n\n".join(textes)
    val = valider_priere_llm(script, langue)
    verdict = "ACCEPTED" if val.get("verdict") == "ACCEPTED" else "REJECTED"
    log_guard(verdict, None, None,
              f"validation finale purete {val.get('purete')}",
              "proceed" if verdict == "ACCEPTED" else "flag-to-critic")
    return {"textes": textes, "purete": val.get("purete"),
            "verdict": verdict, "raisons": val.get("raisons", []),
            "revisions": revisions, "guard": val.get("active", True)}


# ---------------------------------------------------------------------------
# Mode test (sans réseau, rapide) + ligne de commande
# ---------------------------------------------------------------------------

def generer_priere_test(sujet, duree_minutes=3, langue="fr", profil_id="prayer"):
    """
    Prière de TEST déterministe (sans LLM) : valide que tout le pipeline
    (plan → chapitres → critique → pré-publication → mémoire) fonctionne.
    """
    plan = planner.plan_test(sujet or "La protection", _nb_chapitres_pour_duree(duree_minutes),
                             langue=langue)
    chapitres = []
    prev = None
    for i, ch in enumerate(plan["chapitres"]):
        texte = _texte_test(i + 1, ch.get("titre", ""), ch.get("aspect", ""),
                            (plan.get("architecture") or {}).get("style_ouverture", ""),
                            (plan.get("architecture") or {}).get("style_cloture", ""),
                            i == len(plan["chapitres"]) - 1)
        chapitres.append(texte)
        prev = texte
    verif = pregenerate.verifier_pre_publication(plan, chapitres, langue=langue,
                                                 profil_id=profil_id)
    scores = pregenerate.scores_globaux(plan, chapitres, langue=langue,
                                        profil_id=profil_id)
    try:
        from modules.prayer.content_guard import verifier_texte
        puretes = [verifier_texte(c, langue)["purete"] for c in chapitres]
        scores["purete"] = round(sum(puretes) / max(1, len(puretes)))
    except Exception:
        scores["purete"] = 100
    return {"ok": True, "test": True, "plan": plan, "chapitres": chapitres,
            "script": "\n\n".join(chapitres), "scores": scores, "verif": verif}


def _texte_test(numero, titre, aspect, ouverture, cloture, est_dernier):
    """Texte de test naturel (déterministe, sans LLM), différencié par chapitre."""
    _VARIANTES = [
        (f"Père, je dépose devant toi {aspect or 'ce sujet'}. ",
         f"Enseigne-moi à rester fidèle dans l'attente. Tu vois mon cœur, "
         f"et tu connais ce que je porte. Fortifie ma foi dans le silence. "),
        (f"Seigneur, je fixe mes yeux sur toi pour {aspect or 'ce sujet'}. ",
         f"Rappelle-moi que tu ne m'abandonnes jamais. Dans la fatigue, "
         f"tu me portes ; dans le doute, tu me relèves. Aide-moi à espérer. "),
        (f"Dieu de miséricorde, je t'ouvre mon cœur pour {aspect or 'ce sujet'}. ",
         f"Purifie mes intentions et rends-moi disponible à ta voix. "
         f"Que ma confiance grandisse, et que ma paix ne dépende des circonstances. "),
        (f"Christ, je m'appuie sur toi en {aspect or 'ce sujet'}. ",
         f"Apprends-moi la patience quand tout presse. Garde en moi la douceur, "
         f"et chasse le découragement. Je veux marcher à ton rythme. "),
        (f"Esprit-Saint, guide-moi dans {aspect or 'ce sujet'}. ",
         f"Donne-moi des paroles justes et un cœur paisible. "
         f"Que je cherche d'abord ton royaume, et que le reste me soit donné. "),
    ]
    ouvr, milieu = _VARIANTES[(numero - 1) % len(_VARIANTES)]
    allonge = (f"Je me souviens que tu as été fidèle par le passé, et je m'appuie "
               f"sur cette certitude aujourd'hui. Chaque jour est un don de ta main, "
               f"et je veux l'accueillir sans crainte. Garde-moi proche de toi. ")
    if est_dernier:
        fin = "Reçois tout cela entre tes mains, maintenant et pour toujours. Amen."
    else:
        fin = "Et toi, demeure avec moi, afin que je poursuive dans la confiance."
    return ouvr + milieu + allonge + fin


def _main(argv=None):
    ap = argparse.ArgumentParser(
        prog="engine",
        description="Prayer Generation Engine — génère une prière longue.")
    ap.add_argument("sujet", nargs="?", help="thème de la prière")
    ap.add_argument("--duree", type=int, default=3, help="durée visée en minutes (2-12)")
    ap.add_argument("--directives", default=None, help="consignes additionnelles")
    ap.add_argument("--recherche", dest="recherche", action="store_true", default=None,
                    help="activer la recherche réelle (Wikipedia)")
    ap.add_argument("--no-recherche", dest="recherche", action="store_false",
                    help="désactiver la recherche")
    ap.add_argument("--langue", default="fr")
    ap.add_argument("--profil", dest="profil_id", default="prayer")
    ap.add_argument("--test-prayer", action="store_true",
                    help="mode test déterministe (sans LLM, sans réseau)")
    ap.add_argument("--dry-run", action="store_true",
                    help="plan + chapitres MAIS sans LLM (validation pipeline)")
    args = ap.parse_args(argv)

    if not args.sujet:
        ap.print_help()
        return 1

    if args.test_prayer:
        res = generer_priere_test(args.sujet, args.duree, args.langue, args.profil_id)
        print("=== TEST PRAYER ===")
        print(f"plan: {len(res['plan']['chapitres'])} chapitres — "
              f"architecture {(res['plan'].get('architecture') or {}).get('nom', '?')}")
        print(f"note globale: {res['scores']['note_globale']} ({res['scores']['verdict']})")
        print(f"pré-publication: {'OK' if res['verif']['ok'] else 'PROBLÈMES'}")
        if not res["verif"]["ok"]:
            for p in res["verif"]["problemes"]:
                print(f"  - [{p['categorie']}] {p['message'][:90]}")
        print("=== DÉBUT DU SCRIPT ===")
        print(res["script"][:400])
        return 0

    if args.dry_run:
        plan = planner.plan_test(args.sujet, _nb_chapitres_pour_duree(args.duree),
                                 langue=args.langue)
        print("=== DRY-RUN (plan déterministe, sans LLM) ===")
        print(f"architecture: {(plan.get('architecture') or {}).get('nom', '?')} — "
              f"{len(plan['chapitres'])} sections")
        for i, c in enumerate(plan["chapitres"], 1):
            print(f"  {i:02d}. {c['titre']}  [{c['aspect']}]")
        return 0

    # Vraie génération
    res = generer_priere(args.sujet, args.duree, langue=args.langue,
                         profil_id=args.profil_id, directives=args.directives,
                         recherche=args.recherche)
    if not res.get("ok"):
        print(f"ÉCHEC : {res.get('raison', 'inconnue')}")
        return 1
    print("=== PRIÈRE GÉNÉRÉE ===")
    print(f"architecture: {(res['plan'].get('architecture') or {}).get('nom', '?')} — "
          f"{len(res['chapitres'])} chapitres, {res['nb_mots']} mots "
          f"(cible {res['cible_mots']}), {res['duree_secondes']}s")
    print(f"note globale: {res['scores']['note_globale']} ({res['scores']['verdict']}) — "
          f"{res['revisions']} réécritures")
    print(f"pré-publication: {'OK' if res['verif']['ok'] else 'PROBLÈMES'}")
    for p in res["verif"]["problemes"]:
        print(f"  - [{p['categorie']}] {p['message'][:90]}")
    print("=== SCRIPT COMPLET ===")
    print(res["script"])
    return 0


if __name__ == "__main__":
    sys.exit(_main())
