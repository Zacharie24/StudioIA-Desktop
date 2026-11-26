from modules.video.hyperframes_adapter import apply_ffmpeg_preset, choose_preset


def test_prayer_night_preset_is_relevant_and_stable():
    project = {"type_contenu": "priere", "sujet": "Prière pour dormir dans la paix", "visual_style": "prayer_nocturnal"}
    assert choose_preset(project)["id"] in {"prayer-midnight", "prayer-candle"}
    assert choose_preset(project) == choose_preset(project)


def test_kids_preset_and_safe_caption_limits():
    config, preset = apply_ffmpeg_preset({"subtitle_max_chars": 80, "subtitle_margin": 10}, {"type_contenu": "histoire enfant", "sujet": "Le petit lion"}, is_short=True)
    assert preset["id"] in {"kids-storybook", "kids-starlight"}
    assert config["subtitle_max_chars"] == 24
    assert config["subtitle_margin"] >= 92
