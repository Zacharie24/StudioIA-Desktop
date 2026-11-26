from services.media.licensing import allowed_for_production, provenance


def test_known_provider_provenance_is_reusable():
    metadata = provenance("pexels", "https://example.invalid/video.mp4")
    assert metadata["provider"] == "pexels"
    assert metadata["source_url"].startswith("https://")
    assert allowed_for_production(metadata) == (True, "ok")


def test_unknown_and_openverse_without_license_are_not_approved():
    assert allowed_for_production(provenance("unknown"))[0] is False
    assert allowed_for_production(provenance("openverse"))[0] is False
    assert allowed_for_production(provenance("unsplash"))[0] is False
    permitted = provenance("openverse", license_url="https://creativecommons.org/licenses/by/4.0/")
    permitted["commercial_use_checked"] = True
    assert allowed_for_production(permitted) == (True, "ok")
