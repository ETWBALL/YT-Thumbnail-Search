import logging
from pathlib import Path

import httpx
import pytest

from thumbnail_search import caption
from thumbnail_search.caption import (
    CAPTION_CHAIN,
    CAPTION_DETAIL_LINES,
    OPENROUTER_CHAIN,
    _prompt,
    describe_thumbnail,
    iter_caption_models,
    set_cached_caption,
)
from thumbnail_search.pipeline import row_needs_caption


@pytest.fixture(autouse=True)
def _reset_breaker():
    caption.reset_caption_circuit_breaker()
    yield
    caption.reset_caption_circuit_breaker()

APPROVED_MODEL_IDS = (
    "qwen-3.8-27b",
    "gemini-helium",
    "@cf/qwen/qwen3.8-27b",
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "gemini-4-hydrogen",
    "z-ai/glm-5.3-flash",
    "gemini-3.8-flash",
    "minimaxai/minimax-m3.1-flash",
    "gemini-3.6-flash",
    "thinkingmachines/inkling-2-small",
    "gemma-4-31b-it",
    "gemma-4-26b-a4b-it",
    "qwen/qwen3.8-27b",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "thinkingmachines/inkling-2-mini",
    "stepfun-ai/step-5-preview",
)
OPENROUTER_MODEL_IDS = (
    "nvidia/nemotron-3.5-super-vl:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "particle-ai/particle-1:free",
)
CAPTION_JSON = (
    '{"caption":"A shocked face beside a rising chart.","labels":["chart"],'
    '"curiosity_types":["story"],"scroll_stoppers":["face"]}'
)


def _keys(monkeypatch, *, gemini="", nvidia="", groq="", openrouter="") -> None:
    monkeypatch.setattr(caption, "gemini_api_key", lambda: gemini)
    monkeypatch.setattr(caption, "nvidia_api_key", lambda: nvidia)
    monkeypatch.setattr(caption, "groq_api_key", lambda: groq)
    monkeypatch.setattr(caption, "openrouter_api_key", lambda: openrouter)


def _image(tmp_path: Path) -> Path:
    image = tmp_path / "thumb.jpg"
    image.write_bytes(b"jpeg")
    return image


def _gemini_response(url: str, status: int = 200, text: str = CAPTION_JSON) -> httpx.Response:
    request = httpx.Request("POST", url)
    if status != 200:
        return httpx.Response(status, request=request)
    return httpx.Response(
        status,
        json={"candidates": [{"content": {"parts": [{"text": text}]}}]},
        request=request,
    )


def _openai_response(url: str, status: int = 200, text: str = CAPTION_JSON) -> httpx.Response:
    request = httpx.Request("POST", url)
    if status != 200:
        return httpx.Response(status, request=request)
    return httpx.Response(
        status,
        json={"choices": [{"message": {"content": text}}]},
        request=request,
    )


def test_caption_chain_uses_the_approved_model_order():
    assert [model.model_id for model in CAPTION_CHAIN] == list(APPROVED_MODEL_IDS)
    assert [model.provider for model in CAPTION_CHAIN] == [
        "cerebras",
        "gemini",
        "cloudflare",
        "nvidia",
        "gemini",
        "nvidia",
        "gemini",
        "nvidia",
        "gemini",
        "nvidia",
        "gemini",
        "gemini",
        "groq",
        "gemini",
        "gemini",
        "nvidia",
        "nvidia",
    ]
    assert [model.model_id for model in OPENROUTER_CHAIN] == list(OPENROUTER_MODEL_IDS)
    assert [model.model_id for model in iter_caption_models()] == list(APPROVED_MODEL_IDS + OPENROUTER_MODEL_IDS)
    blocked = {"google/gemma-4-31b-it:free", "google/gemma-4-26b-a4b-it:free"}
    assert blocked.isdisjoint(model.model_id for model in iter_caption_models())
    step = next(model for model in CAPTION_CHAIN if model.model_id == "stepfun-ai/step-5-preview")
    nano = next(model for model in OPENROUTER_CHAIN if model.model_id.endswith("reasoning:free"))
    assert step.structured_json is False
    assert nano.structured_json is False
    assert all(model.provider != "gemini" for model in OPENROUTER_CHAIN)


def test_fallback_moves_on_after_two_transient_attempts(monkeypatch, tmp_path):
    _keys(monkeypatch, gemini="gemini-test-key", nvidia="nvidia-test-key", groq="groq-test-key")
    monkeypatch.setattr(caption, "CAPTION_CACHE_PATH", tmp_path / "captions.sqlite")
    monkeypatch.setattr(caption, "GEMINI_MAX_RETRIES", 2)
    sleeps: list[float] = []
    monkeypatch.setattr(caption.time, "sleep", lambda seconds: sleeps.append(seconds))
    calls: list[dict] = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append({"url": url, "body": json or {}, "timeout": timeout})
        if "gemini-helium" in url:
            return _gemini_response(url, status=503)
        return _openai_response(url)

    monkeypatch.setattr(caption.httpx, "post", fake_post)
    described = describe_thumbnail(_image(tmp_path), video_id="vid-order")

    assert described["caption"] == "A shocked face beside a rising chart."
    assert described["curiosity_types"] == ["story"]
    assert len(calls) == 3
    assert all("gemini-helium" in call["url"] for call in calls[:2])
    assert calls[2]["body"]["model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert "integrate.api.nvidia.com" in calls[2]["url"]
    assert calls[2]["body"]["response_format"] == {"type": "json_object"}
    assert all(call["timeout"] == 30 for call in calls)
    assert sleeps == [1]
    trace = caption.current_caption_trace()
    assert trace["model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert trace["tried"] == "gemini-helium,nvidia/nemotron-3.5-super-vl-120b-a12b"


def test_non_transient_failure_uses_one_attempt(monkeypatch, tmp_path):
    _keys(monkeypatch, gemini="gemini-test-key", nvidia="nvidia-test-key")
    monkeypatch.setattr(caption, "CAPTION_CACHE_PATH", tmp_path / "captions.sqlite")
    monkeypatch.setattr(caption, "GEMINI_MAX_RETRIES", 2)
    sleeps: list[float] = []
    monkeypatch.setattr(caption.time, "sleep", lambda seconds: sleeps.append(seconds))
    calls: list[str] = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append(url)
        if "gemini-helium" in url:
            return _gemini_response(url, status=400)
        return _openai_response(url)

    monkeypatch.setattr(caption.httpx, "post", fake_post)
    described = describe_thumbnail(_image(tmp_path), video_id="vid-400")
    assert described["scroll_stoppers"] == ["face"]
    assert len(calls) == 2
    assert sleeps == []


def test_missing_provider_key_skips_that_provider(monkeypatch, tmp_path, caplog):
    _keys(monkeypatch, gemini="gemini-test-key")
    monkeypatch.setattr(caption, "CAPTION_CACHE_PATH", tmp_path / "captions.sqlite")
    monkeypatch.setattr(caption, "GEMINI_MAX_RETRIES", 2)
    monkeypatch.setattr(caption.time, "sleep", lambda _seconds: None)
    calls: list[str] = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append(url)
        if "gemini-helium" in url:
            return _gemini_response(url, status=503)
        return _gemini_response(url)

    monkeypatch.setattr(caption.httpx, "post", fake_post)
    with caplog.at_level(logging.INFO, logger="thumbnail_search.caption"):
        described = describe_thumbnail(_image(tmp_path), video_id="vid-skip")

    assert described["caption"] == "A shocked face beside a rising chart."
    assert len(calls) == 3
    assert all("gemini-helium" in url for url in calls[:2])
    assert "gemini-4-hydrogen" in calls[2]
    assert all("integrate.api.nvidia.com" not in url for url in calls)
    assert all("api.groq.com" not in url for url in calls)
    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "provider=nvidia model=nvidia/nemotron-3.5-super-vl-120b-a12b outcome=skipped" in text
    assert "NVIDIA_API_KEY is not set" in text
    assert "nvidia-test-key" not in text
    assert "gemini-test-key" not in text


def test_missing_gemini_key_still_tries_the_next_provider(monkeypatch, tmp_path, caplog):
    _keys(monkeypatch, groq="groq-test-key")
    monkeypatch.setattr(caption, "CAPTION_CACHE_PATH", tmp_path / "captions.sqlite")
    calls: list[dict] = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append({"url": url, "body": json or {}})
        return _openai_response(url)

    monkeypatch.setattr(caption.httpx, "post", fake_post)
    with caplog.at_level(logging.INFO, logger="thumbnail_search.caption"):
        described = describe_thumbnail(_image(tmp_path), video_id="vid-groq")

    assert described["caption"] == "A shocked face beside a rising chart."
    assert len(calls) == 1
    assert "api.groq.com" in calls[0]["url"]
    assert calls[0]["body"]["model"] == "qwen/qwen3.8-27b"
    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "provider=gemini model=gemini-helium outcome=skipped reason=GEMINI_API_KEY is not set" in text
    assert "provider=groq model=qwen/qwen3.8-27b outcome=produced" in text
    assert "groq-test-key" not in text


def test_step5_preview_omits_structured_json_format(tmp_path):
    image = _image(tmp_path)
    step = next(model for model in CAPTION_CHAIN if model.model_id == "stepfun-ai/step-5-preview")
    nemotron = next(model for model in CAPTION_CHAIN if model.model_id.startswith("nvidia/nemotron"))
    _url, _headers, step_body = caption._request_for(step, image, key="test-nvidia-key")
    _url, _headers, nemotron_body = caption._request_for(nemotron, image, key="test-nvidia-key")
    assert "response_format" not in step_body
    assert nemotron_body["response_format"] == {"type": "json_object"}
    assert "test-nvidia-key" not in str(step_body)


def test_prompt_asks_for_a_longer_caption_than_one_sentence():
    prompt = _prompt()
    assert "one short caption" not in prompt
    assert "as much detail as possible" in prompt
    assert "One short sentence is not enough." in prompt
    assert "more than three or four sentences" in prompt
    for line in CAPTION_DETAIL_LINES:
        assert line in prompt


def test_prompt_names_a_famous_person_only_when_recognized():
    prompt = _prompt()
    assert "Name a famous person who is visible only when you recognize them." in prompt
    assert "Do not guess a name when you are unsure." in prompt
    assert "without inventing a name" in prompt


def test_caption_with_no_tags_is_still_unfinished():
    assert row_needs_caption(
        {"caption": "A one sentence caption.", "curiosity_types": [], "scroll_stoppers": []}
    )
    assert row_needs_caption(
        {"caption": "A one sentence caption.", "curiosity_types": None, "scroll_stoppers": None}
    )
    assert not row_needs_caption(
        {"caption": "A one sentence caption.", "curiosity_types": ["story"], "scroll_stoppers": []}
    )


def test_finished_one_sentence_caption_is_not_sent_again(monkeypatch, tmp_path):
    monkeypatch.setattr(caption, "CAPTION_CACHE_PATH", tmp_path / "captions.sqlite")
    _keys(monkeypatch, gemini="gemini-test-key")
    set_cached_caption(
        "done1",
        {
            "caption": "A short finished caption.",
            "labels": [],
            "curiosity_types": ["story"],
            "scroll_stoppers": [],
        },
    )

    def fail_post(*_args, **_kwargs):
        raise AssertionError("a finished caption must not be sent to a model")

    monkeypatch.setattr(caption.httpx, "post", fail_post)
    described = describe_thumbnail(_image(tmp_path), video_id="done1")
    assert described["caption"] == "A short finished caption."
    assert described["curiosity_types"] == ["story"]


def test_cached_caption_without_tags_is_sent_again(monkeypatch, tmp_path):
    monkeypatch.setattr(caption, "CAPTION_CACHE_PATH", tmp_path / "captions.sqlite")
    _keys(monkeypatch, gemini="gemini-test-key")
    set_cached_caption(
        "again1",
        {
            "caption": "A short caption with no tags.",
            "labels": [],
            "curiosity_types": [],
            "scroll_stoppers": [],
        },
    )
    calls = {"count": 0}

    def fake_post(url, headers=None, json=None, timeout=None):
        calls["count"] += 1
        return _gemini_response(url)

    monkeypatch.setattr(caption.httpx, "post", fake_post)
    described = describe_thumbnail(_image(tmp_path), video_id="again1")
    assert calls["count"] == 1
    assert described["curiosity_types"] == ["story"]
    assert not row_needs_caption(described)
