# -*- coding: utf-8 -*-
"""
modules/automation/pipeline_factory.py — Usine de pipeline unifiée Shorts / Longs.

Sélectionne et construit le bon pipeline selon le type de contenu,
avec gestion des différences de structure de projet :
- short      : plan.json (génération Shorts web)
- long_video : project.json (PipelineAutomation historique)

Garantit une interface commune pour le scheduler nocturne, l'API web
et l'auto-réparation : lancer(job), reprendre(projet, type).

Usage:
    from modules.automation.pipeline_factory import PipelineFactory
    factory = PipelineFactory()
    pipeline = factory.creer("short", projet_id="...")
    resultat = pipeline.lancer(sujet="...", titre="...")
"""

import json
import sys
from pathlib import Path
from typing import Optional, Literal

# Import robuste pour core.paths
try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent.parent.parent
    sys.path.insert(0, str(_rac))
    from core import paths

from modules.automation.job_state import JobStateMachine, JobState

ContentType = Literal["short", "long_video"]


def _log(msg):
    print(f"[PIPELINE_FACTORY] {msg}")


class ShortPipelineAdapter:
    """
    Adaptateur pour la génération de Shorts.

    Délègue à modules/shorts/* (génération Shorts web) tout en
    exposant la même interface que PipelineAutomation pour les
    appels scheduler/API.
    """

    def __init__(self, projet_id: str = "", config: dict = None):
        self.projet_id = projet_id
        self.config = config or {}
        self.resultat = {}

    @property
    def project_type(self) -> str:
        return "short"

    def lancer(self, sujet: str = "", titre: str = "",
               directives: dict = None, publish_at: str = "",
               export_destination: str = "") -> dict:
        """
        Lance la génération complète d'un Short.

        Returns:
            dict: {"ok": bool, "video": str, "projet": str, "erreur": str}
        """
        _log(f"Lancement Short: {titre or sujet}")
        try:
            # Utiliser la génération Shorts existante (web_edition / shorts pipeline)
            from modules.shorts.generer_short import generer_short_complet
            resultat = generer_short_complet(
                sujet=sujet,
                titre=titre,
                projet_id=self.projet_id,
                export_destination=export_destination,
            )
            self.resultat = resultat
            return resultat
        except ImportError:
            # Fallback: essayer modules/shorts/generation ou autre
            try:
                from modules.shorts.pipeline import generer_short
                resultat = generer_short(
                    sujet=sujet,
                    titre=titre,
                    projet_id=self.projet_id,
                    export_destination=export_destination,
                )
                self.resultat = resultat
                return resultat
            except ImportError as e:
                _log(f"  Modules Shorts indisponibles: {e}")
                return {"ok": False, "erreur": f"Modules Shorts indisponibles: {e}"}
        except Exception as e:
            _log(f"  Erreur génération Short: {e}")
            return {"ok": False, "erreur": str(e)}

    def reprendre(self) -> dict:
        """Reprend un Short existant depuis son état."""
        _log(f"Reprise Short: {self.projet_id}")
        try:
            from modules.automation.pipeline import reprendre_job_cli
            return reprendre_job_cli(self.projet_id, "short")
        except Exception as e:
            _log(f"  Erreur reprise Short: {e}")
            return {"ok": False, "erreur": str(e)}


class LongPipelineAdapter:
    """
    Adaptateur pour la génération de vidéos longues.

    Délègue à PipelineAutomation (pipeline historique) avec la même
    interface unifiée que ShortPipelineAdapter.
    """

    def __init__(self, projet_id: str = "", config: dict = None):
        self.projet_id = projet_id
        self.config = config or {}
        self.resultat = {}

    @property
    def project_type(self) -> str:
        return "long_video"

    def lancer(self, sujet: str = "", titre: str = "",
               directives: dict = None, publish_at: str = "",
               export_destination: str = "") -> dict:
        """
        Lance la génération complète d'une vidéo longue.

        Returns:
            dict: {"ok": bool, "video": str, "projet": str, "erreur": str}
        """
        _log(f"Lancement Long: {titre or sujet}")
        try:
            from modules.automation.pipeline import PipelineAutomation
            pipeline = PipelineAutomation(
                profil_id=self.config.get("profil_id", "prayer"),
                directives=directives,
            )
            resultat = pipeline.executer(force_generer=True)
            self.resultat = resultat
            return {
                "ok": bool(resultat.get("succes", False)),
                "video": resultat.get("fichier_video", ""),
                "projet": resultat.get("projet_creer", ""),
                "erreur": resultat.get("erreur", ""),
            }
        except Exception as e:
            _log(f"  Erreur génération Long: {e}")
            return {"ok": False, "erreur": str(e)}

    def reprendre(self) -> dict:
        """Reprend une vidéo longue existante depuis son état."""
        _log(f"Reprise Long: {self.projet_id}")
        try:
            from modules.automation.pipeline import reprendre_job_cli
            return reprendre_job_cli(self.projet_id, "long_video")
        except Exception as e:
            _log(f"  Erreur reprise Long: {e}")
            return {"ok": False, "erreur": str(e)}


class PipelineFactory:
    """
    Usine à pipelines : retourne l'adaptateur correct selon le type de contenu.
    Point d'entrée unique pour scheduler, API web et auto-réparation.
    """

    def __init__(self, config: dict = None):
        self.config = config or {}

    def creer(self, content_type: ContentType, projet_id: str = "") -> object:
        """
        Crée l'adaptateur pipeline pour le type demandé.

        Args:
            content_type: "short" ou "long_video"
            projet_id: ID projet existant (pour reprise) ou vide (nouveau)

        Returns:
            ShortPipelineAdapter | LongPipelineAdapter
        """
        if content_type == "short":
            return ShortPipelineAdapter(projet_id=projet_id, config=self.config)
        return LongPipelineAdapter(projet_id=projet_id, config=self.config)

    def lancer(self, content_type: ContentType, sujet: str = "", titre: str = "",
               directives: dict = None, publish_at: str = "",
               export_destination: str = "", projet_id: str = "") -> dict:
        """
        Lance la génération via le bon pipeline.

        Returns:
            dict: {"ok": bool, "video": str, "projet": str, "erreur": str}
        """
        adapter = self.creer(content_type, projet_id=projet_id)
        return adapter.lancer(
            sujet=sujet, titre=titre, directives=directives,
            publish_at=publish_at, export_destination=export_destination,
        )

    def reprendre(self, content_type: ContentType, projet_id: str) -> dict:
        """
        Reprend un job existant via le bon pipeline.

        Returns:
            dict: {"ok": bool, "projet": str, "erreur": str}
        """
        adapter = self.creer(content_type, projet_id=projet_id)
        return adapter.reprendre()


def creer_pipeline(content_type: ContentType, projet_id: str = "", config: dict = None):
    """Fonction de convenience : crée l'adaptateur pipeline."""
    return PipelineFactory(config).creer(content_type, projet_id)


def lancer_pipeline(content_type: ContentType, sujet: str = "", titre: str = "",
                    directives: dict = None, publish_at: str = "",
                    export_destination: str = "", projet_id: str = "") -> dict:
    """Fonction de convenience : lance la génération via le bon pipeline."""
    return PipelineFactory().lancer(
        content_type, sujet=sujet, titre=titre, directives=directives,
        publish_at=publish_at, export_destination=export_destination,
        projet_id=projet_id,
    )


def reprendre_pipeline(content_type: ContentType, projet_id: str) -> dict:
    """Fonction de convenience : reprend un job via le bon pipeline."""
    return PipelineFactory().reprendre(content_type, projet_id)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Pipeline Factory — test")
    parser.add_argument("--type", choices=["short", "long_video"], default="short")
    parser.add_argument("--projet-id", default="")
    parser.add_argument("--action", choices=["lancer", "reprendre"], default="lancer")
    args = parser.parse_args()

    factory = PipelineFactory()
    if args.action == "lancer":
        resultat = factory.lancer(args.type, projet_id=args.projet_id)
    else:
        resultat = factory.reprendre(args.type, args.projet_id)
    print(json.dumps(resultat, ensure_ascii=False, indent=2))
