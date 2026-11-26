from pathlib import Path

import pytest

from modules.human_touch.intro_voice import creer_srt_intro, fusionner_srt_intro


def test_creer_srt_intro_repartit_toute_la_transcription(tmp_path: Path):
    texte = (
        "Bonsoir et bienvenue. Prenons ce moment pour nous approcher de Dieu. "
        "Respire calmement, puis commençons ensemble."
    )
    sortie = tmp_path / "intro.srt"

    creer_srt_intro(texte, 12.0, sortie)

    contenu = sortie.read_text(encoding="utf-8")
    assert "Bonsoir et bienvenue." in contenu
    assert "Respire calmement" in contenu
    assert "00:00:00," in contenu
    assert "00:00:11," in contenu


def test_creer_srt_intro_refuse_une_transcription_absente(tmp_path: Path):
    with pytest.raises(ValueError, match="transcription exacte"):
        creer_srt_intro("", 10.0, tmp_path / "intro.srt")


def test_fusionner_srt_intro_decale_le_programme_principal(tmp_path: Path):
    intro = tmp_path / "intro.srt"
    principal = tmp_path / "principal.srt"
    sortie = tmp_path / "global.srt"
    intro.write_text(
        "1\n00:00:00,250 --> 00:00:04,800\nBienvenue.\n",
        encoding="utf-8",
    )
    principal.write_text(
        "1\n00:00:00,000 --> 00:00:03,000\nLa prière commence.\n",
        encoding="utf-8",
    )

    assert fusionner_srt_intro(intro, principal, sortie, intro_duree=5.0)

    contenu = sortie.read_text(encoding="utf-8")
    assert "00:00:00,250 --> 00:00:04,800" in contenu
    assert "00:00:05,000 --> 00:00:08,000" in contenu
    assert "Bienvenue." in contenu
    assert "La prière commence." in contenu
