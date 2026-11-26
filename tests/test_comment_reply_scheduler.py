from modules.youtube_analyzer import comment_reply_scheduler as scheduler
from modules.automation.programmation import _affecter_demandes_priere


def _paths(monkeypatch, tmp_path):
    monkeypatch.setattr(scheduler, "ROOT", tmp_path)
    monkeypatch.setattr(scheduler, "QUEUE_PATH", tmp_path / "queue.json")
    monkeypatch.setattr(scheduler, "LEDGER_PATH", tmp_path / "sent.json")


def test_enqueue_is_idempotent_for_the_same_comment(monkeypatch, tmp_path):
    _paths(monkeypatch, tmp_path)
    first = scheduler.enqueue_reply(
        account_id="channel_a", target_video_id="abcdefghijk", target_title="Prayer",
        source_comment_id="comment-1", reply_text="Thank you. https://youtu.be/abcdefghijk",
    )
    second = scheduler.enqueue_reply(
        account_id="channel_a", target_video_id="abcdefghijk", target_title="Prayer",
        source_comment_id="comment-1", reply_text="Thank you. https://youtu.be/abcdefghijk",
    )
    assert first["ok"] and second["ok"]
    assert second["duplicate"]
    assert first["job_id"] == second["job_id"]
    assert len(scheduler.list_jobs()) == 1


def test_worker_defers_reply_while_target_video_is_not_public(monkeypatch, tmp_path):
    _paths(monkeypatch, tmp_path)
    scheduler.enqueue_reply(
        account_id="channel_a", target_video_id="abcdefghijk", target_title="Prayer",
        source_comment_id="comment-1", reply_text="Reply https://youtu.be/abcdefghijk",
    )
    class FakeYoutube:
        pass
    monkeypatch.setattr("modules.youtube_analyzer.comment_reply_workflow._youtube", lambda _account: FakeYoutube())
    monkeypatch.setattr(scheduler, "_public_video", lambda _youtube, _video: False)
    monkeypatch.setattr(scheduler, "_resolve_source_comment", lambda *_args: (_ for _ in ()).throw(AssertionError("must not inspect/send a reply before publication")))
    counts = scheduler.process_once()
    assert counts["waiting"] == 1
    assert scheduler.list_jobs()[0]["status"] == "waiting_public"


def test_worker_marks_sent_once_after_video_is_public(monkeypatch, tmp_path):
    _paths(monkeypatch, tmp_path)
    from modules.youtube_analyzer import comment_reply_workflow
    monkeypatch.setattr(comment_reply_workflow, "LEDGER_PATH", tmp_path / "sent.json")
    scheduler.enqueue_reply(
        account_id="channel_a", target_video_id="abcdefghijk", target_title="Prayer",
        source_comment_id="comment-1", reply_text="A prayer for you. https://youtu.be/abcdefghijk",
    )
    class FakeInsert:
        def execute(self):
            return {"id": "reply-1"}
    class FakeComments:
        def insert(self, **_kwargs):
            return FakeInsert()
    class FakeYoutube:
        def comments(self):
            return FakeComments()
    monkeypatch.setattr(comment_reply_workflow, "_youtube", lambda _account: FakeYoutube())
    monkeypatch.setattr(scheduler, "_public_video", lambda _youtube, _video: True)
    monkeypatch.setattr(scheduler, "_resolve_source_comment", lambda *_args: "comment-1")
    assert scheduler.process_once()["sent"] == 1
    assert scheduler.list_jobs()[0]["status"] == "sent"
    assert scheduler.process_once()["checked"] == 0
    ledger = scheduler._read(tmp_path / "sent.json", {})
    assert len(ledger["sent"]) == 1


def test_campaign_assigns_two_distinct_prayer_requests_to_shorts_only():
    plan = [
        {"type": "long", "statut": "en_attente"},
        {"type": "short", "statut": "en_attente"},
        {"type": "short", "statut": "en_attente"},
        {"type": "short", "statut": "en_attente"},
    ]
    requests = [{"comment_id": f"comment-{n}", "themes": ["paix"]} for n in range(1, 4)]
    assert _affecter_demandes_priere(plan, requests, maximum=2) == 2
    assert plan[0].get("prayer_request") is None
    assert [slot.get("prayer_request", {}).get("comment_id") for slot in plan[1:]] == ["comment-1", "comment-2", None]
