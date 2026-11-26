# -*- coding: utf-8 -*-
from services.media.christian_safety import (
    est_requete_appropriee,
    requetes_sures_pour_sujet,
)
from services.media.media_library import MediaLibrary


def test_rejects_sacred_figure_representations_but_keeps_neutral_symbols():
    assert not est_requete_appropriee("saint statue in church")
    assert not est_requete_appropriee("portrait of Jesus Christ")
    assert not est_requete_appropriee("angel wings religious painting")
    assert est_requete_appropriee("cross at twilight calm landscape")
    assert est_requete_appropriee("family at home warm evening")


def test_christian_queries_keep_safe_script_scenes_and_dark_calm_priority():
    queries = requetes_sures_pour_sujet(
        "Prière du soir pour protéger ma famille pendant la pluie",
        ["family at home warm evening", "rain on window quiet home", "saint statue"],
        limite=20,
    )

    assert "family at home warm evening" in queries
    assert "rain on window quiet home" in queries
    assert "saint statue" not in queries
    assert any("dark" in query or "dusk" in query or "night" in query for query in queries)


def test_media_library_filters_forbidden_scene_queries_before_download(monkeypatch):
    captured = {}
    library = MediaLibrary()

    monkeypatch.setattr(
        "services.media.media_library.suggerer_themes_pour_sujet",
        lambda *args, **kwargs: {"principaux": ["quiet forest at dusk"], "francais": [], "mots_cles": []},
    )
    monkeypatch.setattr(
        library,
        "_approvisionner_si_besoin",
        lambda themes, **kwargs: captured.setdefault("themes", themes) or {},
    )
    monkeypatch.setattr(library, "_selectionner_videos", lambda *args, **kwargs: [])

    library.preparer_medias_pour_projet(
        "Prière du soir", 60, visual_queries=["family at home warm evening", "saint statue"],
    )

    assert "family at home warm evening" in captured["themes"]
    assert "saint statue" not in captured["themes"]
