import json
import sys
from types import SimpleNamespace
import pytest
from modules.automation import progress as p


@pytest.fixture
def clock(monkeypatch, tmp_path):
    # Separate test process: no production cancellation or project writes.
    monkeypatch.setattr(p, "JobStateMachine", None)
    monkeypatch.setattr(p.paths, "DATA_DIR", tmp_path)
    monkeypatch.setitem(sys.modules, "modules.automation.cancellation", SimpleNamespace(
        get_cancellation_token=lambda *a,**k: None,
        remove_cancellation_token=lambda *a,**k: None))
    state = {"mono":10.0, "wall":1000.0}
    monkeypatch.setattr(p, "time", SimpleNamespace(monotonic=lambda:state["mono"],time=lambda:state["wall"]))
    p.init(job_id="test")
    return state, tmp_path


def test_elapsed_monotonic_and_frozen(clock):
    time, root = clock
    time.update(mono=12.75, wall=500)
    assert p.get()["elapsed_seconds"] == 2.75
    assert not list(root.rglob("*.json"))
    p.etape("audio", "Audio", 25)
    p.fin(resultat={"fichier_video":"test.mp4"})
    time["mono"] = 100
    snapshot = p.get()
    assert snapshot["elapsed_seconds"] == 2.75
    assert snapshot["pct"] == 100 and snapshot["job_state"] == "COMPLETED"
    assert not snapshot["en_cours"] and not snapshot["attente_humaine"]
    assert snapshot["etapes"][0]["statut"] == "termine"
    files = list(root.rglob("*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text())["elapsed_seconds"] == 2.75
    p.fin()
    p.etape("audio", "Late callback", 30)
    p.terminer_etape("audio")
    assert p.get()["pct"] == 100
    assert len(list(root.rglob("*.json"))) == 1


def test_waits_included(clock):
    time, _ = clock
    p.attendre_humaine("Review", 30)
    time["mono"] = 130
    p.reprendre()
    p.fin()
    assert p.get()["elapsed_seconds"] == 120
    assert not p.get()["attente_humaine"]


@pytest.mark.parametrize("state,error", [("RUNNING","failed"),("CANCELLED",None),("STOPPED",None),
                                        ("PARTIAL",None),("FAILED",None),("RECOVERABLE",None)])
def test_failure_never_100(clock, state, error):
    p.set_job_state(state,pct=100)
    p.fin(erreur=error)
    assert p.get()["pct"] <= 99
    assert p.get()["job_state"] != "COMPLETED"
    assert not p.get()["en_cours"]


def test_next_run_resets(clock):
    time, _ = clock
    p.fin()
    time["mono"] = 40
    p.init(job_id="next")
    assert p.get()["elapsed_seconds"] == 0
    assert p.get()["termine_le"] is None
    assert p.get()["pct"] == 0


def test_result_error_is_failure(clock):
    p.fin(resultat={"fait":False,"erreurs":["missing video"]})
    assert p.get()["job_state"] == "FAILED"


def test_activity_and_snapshot_are_safe(clock):
    p.etape("audio","audio",30,sub_status={"last_activity":"chunk"})
    snapshot = p.get()
    snapshot["sub_status"]["stage"] = "wrong"
    snapshot["etapes"].clear()
    assert p.get()["sub_status"]["stage"] != "wrong"
    assert p.get()["etapes"]


def test_history_write_failure_does_not_break_completion(clock, monkeypatch):
    from pathlib import Path
    def fail(*a,**kw):
        raise OSError("read only")
    monkeypatch.setattr(Path,"write_text",fail)
    p.fin()
    assert p.get()["job_state"] == "COMPLETED"
