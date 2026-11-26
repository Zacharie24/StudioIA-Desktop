import json
import wave
from pathlib import Path
from types import SimpleNamespace

from core.profiles.content_profiles import (
    normalize_content_type,
    profile_for_content_type,
    project_content_profile,
    stamp_project_profile,
)
from core.profiles.profile_manager import ProfileManager
from modules.brain.generate_script import get_prompt_chapitre, get_prompt_plan
from modules.brain.script_analysis import analyser_projet


def _write_wav(path: Path, duration: float = 2.0, rate: int = 8000):
    frames = int(duration * rate)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(b"\x00\x00" * frames)


def test_content_profile_aliases_are_stable():
    assert normalize_content_type("priere_ht") == "priere"
    assert normalize_content_type("Fun Facts") == "fun_facts"
    assert profile_for_content_type("documentaire") == "documentary"
    assert profile_for_content_type("information") == "educational"


def test_old_non_prayer_project_cannot_keep_hardcoded_prayer_profile():
    project = {"type_contenu": "storytelling", "meta": {"profil": "prayer"}}
    assert project_content_profile(project) == "storytelling"
    migrated = stamp_project_profile(project)
    assert migrated["schema_version"] == 2
    assert migrated["content_profile"] == "storytelling"
    assert migrated["meta"]["profil"] == "storytelling"


def test_all_specialized_profiles_are_loadable():
    manager = ProfileManager()
    for profile_id in ("prayer", "storytelling", "fun_facts", "educational", "documentary", "default"):
        profile = manager.charger(profile_id)
        assert profile and profile["id"] == profile_id
        assert profile["toutes_regles"]


def test_storytelling_prompt_does_not_receive_prayer_rules():
    prompt = get_prompt_chapitre(
        "storytelling", "Sarah entend frapper à minuit", 1, 3,
        "Les coups dans le couloir", 300, "fr",
    )
    assert "HISTOIRE CONTINUE" in prompt
    assert "PAS de saints" not in prompt
    assert "Parler directement a Dieu" not in prompt


def test_fact_plan_forbids_fabricated_sources():
    prompt = get_prompt_plan("fun_facts", "les pieuvres", 4, "fr")
    assert "N'invente jamais" in prompt
    assert "statistique" in prompt
    assert "Faits étonnants" in prompt


def test_storyboard_uses_audio_duration_and_character_bible(tmp_path):
    (tmp_path / "chapters").mkdir()
    (tmp_path / "audio").mkdir()
    text = (
        "Sarah attendait dans sa chambre. La pluie frappait les fenêtres. "
        "Puis Sarah entendit trois coups dans le couloir. Elle ouvrit lentement la porte."
    )
    (tmp_path / "chapters" / "ch01.txt").write_text(text, encoding="utf-8")
    _write_wav(tmp_path / "audio" / "ch01.wav", duration=8.0)
    project = stamp_project_profile({
        "id": "story-test", "type_contenu": "storytelling", "langue": "fr",
        "chapitres": [{
            "id": "ch01", "titre": "Minuit",
            "script_file": "chapters/ch01.txt", "audio_file": "audio/ch01.wav",
        }],
    })
    (tmp_path / "project.json").write_text(json.dumps(project), encoding="utf-8")

    result = analyser_projet(str(tmp_path), "fr")

    storyboard = result["storyboard"]
    assert storyboard["profile_id"] == "storytelling"
    assert storyboard["beats"]
    assert abs(storyboard["duration"] - 8.0) < 0.05
    assert any(character["name"] == "Sarah" for character in storyboard["character_bible"])
    assert (tmp_path / "review" / "storyboard.json").is_file()


def test_media_cache_records_provenance(tmp_path, monkeypatch):
    from services.media import local_cache

    monkeypatch.setattr(local_cache, "CACHE_ROOT", tmp_path / "cache")
    monkeypatch.setattr(local_cache, "MANIFEST", tmp_path / "cache" / "manifest.json")
    source = tmp_path / "source.bin"
    source.write_bytes(b"valid-media")
    validator = lambda path: SimpleNamespace(valid=Path(path).is_file() and Path(path).stat().st_size > 0)

    cached = local_cache.put(
        "https://example.test/media", source, "videos", validator,
        query="rainy corridor", metadata={"provider": "pexels", "license_name": "Pexels License", "commercial_use_checked": True},
    )

    assert cached
    manifest = json.loads(local_cache.MANIFEST.read_text(encoding="utf-8"))
    item = next(iter(manifest["items"].values()))
    assert item["provenance"]["provider"] == "pexels"
    assert item["provenance"]["license_name"] == "Pexels License"
