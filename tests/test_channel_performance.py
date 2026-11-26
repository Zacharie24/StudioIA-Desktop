from datetime import datetime, timezone, timedelta

from modules.content.channel_performance import select_examples, performance_context


def video(vid,views,days=30,kind="long",language="fr",privacy="public"):
    return {"id":vid,"title":vid,"views":views,"video_format":kind,"language":language,
            "privacy":privacy,"published_at":(datetime.now(timezone.utc)-timedelta(days=days)).isoformat()}


def test_selection_separates_format_language_and_young_videos():
    videos = [video("best",900),video("lower",60),video("young",99999,days=1),
              video("short",99999,kind="short"),video("english",99999,language="en"),
              video("private",99999,privacy="private")]
    result = select_examples(videos,"long","fr")
    assert result["comparable_count"] == 2
    assert [v["id"] for v in result["examples"]] == ["best"]


def test_cache_is_scoped_and_avoids_repeat_requests(tmp_path):
    calls=[]
    def fetch(**kwargs):
        calls.append(kwargs)
        return {"ok":True,"channel":{"id":"UC-A"},"videos":[video("winner",300)]}
    prompt, report = performance_context("accountA","long","fr",root=tmp_path,fetch=fetch)
    performance_context("accountA","long","fr",root=tmp_path,fetch=fetch)
    assert len(calls)==1
    assert report["channel_id"]=="UC-A" and "winner" in prompt
    assert "pas des vues récentes" in prompt
    performance_context("accountB","long","fr",root=tmp_path,fetch=fetch)
    assert len(calls)==2


def test_wrong_channel_and_api_failure_do_not_leak_evidence(tmp_path):
    fetch=lambda **kwargs:{"ok":True,"channel":{"id":"wrong"},"videos":[video("secret",999)]}
    prompt,report=performance_context("accountA","long","fr",expected_channel_id="expected",root=tmp_path,fetch=fetch)
    assert not prompt and report["status"]=="channel_mismatch"
    prompt,report=performance_context("accountB","long","fr",root=tmp_path,fetch=lambda **kw:{"ok":False})
    assert not prompt and report["status"]=="unavailable"


def test_script_structure_join_uses_remote_id_and_account(tmp_path):
    import json
    from modules.content.channel_performance import linked_script_examples
    project=tmp_path/"prayer"
    project.mkdir()
    (project/"project.json").write_text(json.dumps({"langue":"fr"}),encoding="utf-8")
    (project/"script.txt").write_text("Début.\n\nDéveloppement.\n\nConclusion.",encoding="utf-8")
    (project/"youtube_upload_queue.json").write_text(json.dumps({"account_id":"a","videos":[{"video_id":"winner","video":"long.mp4"}]}),encoding="utf-8")
    result=linked_script_examples(tmp_path,"a",[{"id":"winner"}],"fr")
    assert len(result)==1 and result[0]["paragraph_count"]==3
    assert linked_script_examples(tmp_path,"b",[{"id":"winner"}],"fr")==[]
    assert linked_script_examples(tmp_path,"a",[{"id":"same-title-other-id"}],"fr")==[]
