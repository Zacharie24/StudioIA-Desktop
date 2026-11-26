from modules.automation import resource_manager


def test_ready_to_start_rejects_overloaded_machine(monkeypatch):
    monkeypatch.setattr(resource_manager, "snapshot", lambda: {
        "available": True, "cpu_percent": 95.0, "ram_percent": 84.0,
        "ram_available_gib": 1.0,
    })
    result = resource_manager.ready_to_start()
    assert result["ok"] is False
    assert len(result["reasons"]) == 2


def test_ready_to_start_allows_unknown_monitor(monkeypatch):
    monkeypatch.setattr(resource_manager, "snapshot", lambda: {"available": False})
    assert resource_manager.ready_to_start()["ok"] is True
