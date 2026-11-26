import json
from pathlib import Path

from modules.content.natural_style import channel_references, natural_style


def make_project(root, name, account="default", language="fr"):
    folder = root / name
    folder.mkdir()
    (folder / "project.json").write_text(json.dumps({
        "youtube_account_id": account, "type_contenu": "priere",
        "langue": language, "sujet": name}), encoding="utf-8")
    (folder / "script.txt").write_text("Un exemple " * 200, encoding="utf-8")
    return folder


def test_references_are_account_and_language_scoped(tmp_path):
    make_project(tmp_path, "reference_fr")
    make_project(tmp_path, "autre_compte", account="unspoken")
    make_project(tmp_path, "autre_langue", language="en")
    result = channel_references(tmp_path, "default", "priere", "fr")
    assert "reference_fr" in result
    assert "autre_compte" not in result and "autre_langue" not in result
    assert "succès non confirmés" in result
    assert len(result) < 2000


def test_no_implicit_active_account(tmp_path):
    make_project(tmp_path, "existing")
    assert channel_references(tmp_path, None, "priere", "fr") == ""


def test_exclude_current_and_invalid_project(tmp_path):
    current = make_project(tmp_path, "current")
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "project.json").write_text("invalid", encoding="utf-8")
    assert channel_references(tmp_path, "default", "priere", "fr", current) == ""


def test_contract_forbids_fabricated_authenticity():
    assert "N'invente jamais un souvenir personnel" in natural_style()


def test_long_online_duration_and_intro_parameters():
    from modules.brain.generate_script import generer_plan_online
    import inspect
    signature = inspect.signature(generer_plan_online)
    assert "duree_minutes" in signature.parameters
    assert "intro_mode" in signature.parameters


def test_recording_timer_is_optional_and_not_capped():
    template = (Path(__file__).resolve().parents[1] / "web/templates/human_touch.html").read_text(encoding="utf-8")
    assert 'id="dureeInput" value="30" min="10" step="1"' in template
    assert "getElementById('recAutoStop').checked" in template


def test_long_chapter_budget_is_not_limited_to_512(monkeypatch):
    from modules.brain import generate_script as module
    calls=[]
    monkeypatch.setattr(module,"choisir_providers",lambda:{"chapitre":"local"})
    monkeypatch.setattr(module,"activer_recherche_web",lambda:False)
    monkeypatch.setattr(module,"appeler_ollama",lambda prompt,**kwargs:(calls.append((prompt,kwargs)) or "Texte", "mock"))
    assert module.generer_chapitre("Paix",1,5,"Retrouver le calme",520,"priere","fr") == "Texte"
    assert calls[0][1]["max_tokens"] > 1024
    assert "QUALITÉ ORALE ET ORIGINALITÉ" in calls[0][0]


def test_same_guidance_is_in_plan_and_chapters():
    from modules.brain.generate_script import get_prompt_plan, get_prompt_chapitre
    assert "QUALITÉ ORALE ET ORIGINALITÉ" in get_prompt_plan("priere","Paix",5,"en")
    assert "QUALITÉ ORALE ET ORIGINALITÉ" in get_prompt_chapitre("storytelling","A journey",1,5,"Start",400,"en")
