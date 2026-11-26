from modules import remote_access


def test_remote_status_is_safe_when_tailscale_is_missing(monkeypatch):
    monkeypatch.setattr(remote_access, "executable", lambda: None)
    result = remote_access.status()
    assert result["installed"] is False
    assert result["connected"] is False


def test_remote_enable_never_exposes_unconnected_device(monkeypatch):
    monkeypatch.setattr(remote_access, "status", lambda: {"installed": True, "connected": False, "message": "login"})
    assert remote_access.enable()["connected"] is False
