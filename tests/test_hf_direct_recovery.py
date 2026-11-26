from modules import hf_direct


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = ""

    def json(self):
        return self._body


def test_empty_hf_answer_uses_only_token_supported_hf_fallback(monkeypatch):
    from core import paths

    monkeypatch.setattr(paths, "lire_config", lambda: {
        "huggingface": {
            "model": "Qwen/Qwen3-14B", "api_key": "test-token",
            "text_fallback_models": ["Qwen/Qwen3.5-9B"],
        }
    })
    attempted = []

    def fake_request(method, url, headers=None, timeout=None, **kwargs):
        if url.endswith("/models"):
            return FakeResponse(200, {"data": [
                {"id": "Qwen/Qwen3-14B"}, {"id": "Qwen/Qwen3.5-9B"},
            ]})
        model = kwargs["json"]["model"]
        attempted.append(model)
        if model == "Qwen/Qwen3-14B":
            return FakeResponse(200, {"choices": [{
                "finish_reason": "stop",
                "message": {"content": "", "reasoning_content": "private reasoning"},
            }], "usage": {"completion_tokens": 42}})
        return FakeResponse(200, {"choices": [{
            "finish_reason": "stop", "message": {"content": "Script valide."},
        }]})

    monkeypatch.setattr(hf_direct.requests, "request", fake_request)
    api = hf_direct.HuggingFaceDirectAPI(api_key="test-token")
    monkeypatch.setattr(api, "_supported_models", lambda timeout=15: {
        "Qwen/Qwen3-14B", "Qwen/Qwen3.5-9B",
    })

    result = api.generate_text("Écris un script", model="Qwen/Qwen3-14B")

    assert result == "Script valide."
    assert attempted == ["Qwen/Qwen3-14B", "Qwen/Qwen3.5-9B"]


def test_list_content_parts_are_parsed_as_visible_text(monkeypatch):
    from core import paths

    monkeypatch.setattr(paths, "lire_config", lambda: {
        "huggingface": {"model": "Qwen/Qwen3-14B", "api_key": "test-token"}
    })
    monkeypatch.setattr(hf_direct, "_request_with_network_retry", lambda *a, **k: FakeResponse(200, {
        "choices": [{"finish_reason": "stop", "message": {"content": [
            {"type": "text", "text": "Bonjour"}, {"type": "text", "text": " le monde."},
        ]}}]
    }))
    api = hf_direct.HuggingFaceDirectAPI(api_key="test-token")

    assert api.generate_text("prompt", model="Qwen/Qwen3-14B") == "Bonjour le monde."


def test_length_truncation_retries_same_hf_model_with_larger_token_budget(monkeypatch):
    from core import paths

    monkeypatch.setattr(paths, "lire_config", lambda: {
        "huggingface": {"model": "Qwen/Qwen3-14B", "api_key": "test-token"}
    })
    api = hf_direct.HuggingFaceDirectAPI(api_key="test-token")
    attempted = []

    def generate_once(prompt, model, max_tokens, temperature, timeout):
        attempted.append((model, max_tokens))
        if len(attempted) == 1:
            raise hf_direct.HuggingFaceError(
                "Hugging Face a répondu sans texte exploitable "
                "(finish_reason=length, reasoning_only=False, completion_tokens=512)."
            )
        return "Script de prière exploitable."

    monkeypatch.setattr(api, "_generate_text_once", generate_once)

    result = api.generate_text("Écris un script", model="Qwen/Qwen3-14B", max_tokens=512)

    assert result == "Script de prière exploitable."
    assert attempted == [("Qwen/Qwen3-14B", 512), ("Qwen/Qwen3-14B", 1024)]


def test_uses_third_supported_hf_model_when_two_models_return_no_text(monkeypatch):
    from core import paths

    monkeypatch.setattr(paths, "lire_config", lambda: {
        "huggingface": {"model": "Qwen/Qwen3-14B", "api_key": "test-token"}
    })
    api = hf_direct.HuggingFaceDirectAPI(api_key="test-token")
    monkeypatch.setattr(api, "_supported_models", lambda timeout=15: {
        "Qwen/Qwen3-14B", "Qwen/Qwen3.5-9B", "meta-llama/Llama-3.3-70B-Instruct",
    })
    attempted = []

    def generate_once(prompt, model, max_tokens, temperature, timeout):
        attempted.append(model)
        if model != "meta-llama/Llama-3.3-70B-Instruct":
            raise hf_direct.HuggingFaceError("Réponse sans texte exploitable.")
        return "Texte généré par le troisième modèle."

    monkeypatch.setattr(api, "_generate_text_once", generate_once)

    result = api.generate_text("Écris un script", model="Qwen/Qwen3-14B")

    assert result == "Texte généré par le troisième modèle."
    assert attempted == [
        "Qwen/Qwen3-14B", "Qwen/Qwen3.5-9B", "meta-llama/Llama-3.3-70B-Instruct",
    ]


def test_no_fallback_is_attempted_when_hf_model_list_does_not_support_it(monkeypatch):
    from core import paths
    import pytest

    monkeypatch.setattr(paths, "lire_config", lambda: {
        "huggingface": {
            "model": "Qwen/Qwen3-14B", "api_key": "test-token",
            "text_fallback_models": ["Qwen/Qwen3.5-9B"],
        }
    })
    attempted = []

    def fake_request(method, url, headers=None, timeout=None, **kwargs):
        if url.endswith("/models"):
            return FakeResponse(200, {"data": [{"id": "Qwen/Qwen3-14B"}]})
        attempted.append(kwargs["json"]["model"])
        return FakeResponse(200, {"choices": [{"finish_reason": "stop", "message": {"content": ""}}]})

    monkeypatch.setattr(hf_direct.requests, "request", fake_request)
    api = hf_direct.HuggingFaceDirectAPI(api_key="test-token")
    monkeypatch.setattr(api, "_supported_models", lambda timeout=15: {"Qwen/Qwen3-14B"})

    with pytest.raises(hf_direct.HuggingFaceError, match="Aucun modèle de secours Hugging Face"):
        api.generate_text("prompt", model="Qwen/Qwen3-14B")
    assert attempted == ["Qwen/Qwen3-14B"]
