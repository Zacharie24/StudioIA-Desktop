import json

from core.channels.channel_manager import ChannelManager


def test_channel_manager_create_update_and_default(tmp_path):
    manager = ChannelManager(tmp_path / "channels.json")

    first = manager.create({
        "name": "Histoires du soir",
        "languages": "fr, en",
        "content_profiles": "storytelling, documentary",
        "visual_mode": "videos",
    })
    second = manager.create({"name": "Faits étonnants", "visual_mode": "invalid"})

    listed = manager.list()
    assert listed[0]["id"] == first["id"]
    assert listed[0]["is_default"] is True
    assert first["languages"] == ["fr", "en"]
    assert second["visual_mode"] == "mix"

    manager.set_default(second["id"])
    manager.update(second["id"], {"default_voice_id": "edge:female"})
    assert manager.default()["id"] == second["id"]
    assert manager.get(second["id"])["default_voice_id"] == "edge:female"


def test_channel_manager_never_persists_oauth_secrets(tmp_path):
    store = tmp_path / "channels.json"
    manager = ChannelManager(store)
    manager.create({
        "name": "Chaîne sûre",
        "youtube_account_id": "account-reference-only",
        "access_token": "secret-access-token",
        "refresh_token": "secret-refresh-token",
        "client_secret": "secret-client-value",
    })

    raw = store.read_text(encoding="utf-8")
    parsed = json.loads(raw)
    assert "secret-access-token" not in raw
    assert "secret-refresh-token" not in raw
    assert "secret-client-value" not in raw
    channel = next(iter(parsed["channels"].values()))
    assert channel["youtube_account_id"] == "account-reference-only"

