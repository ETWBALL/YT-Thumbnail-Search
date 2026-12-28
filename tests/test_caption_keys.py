"""Multi-key loading and rotation for caption providers."""

from __future__ import annotations

import pytest

from thumbnail_search import caption
from thumbnail_search.caption import provider_keys


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (
        "GEMINI_API_KEY", "GEMINI_API_KEYS",
        "GROQ_API_KEY", "GROQ_API_KEYS",
        "NVIDIA_API_KEY", "NVIDIA_API_KEYS",
        "OPENROUTER_API_KEY", "OPENROUTER_API_KEYS",
    ):
        monkeypatch.delenv(name, raising=False)
    for index in range(2, 11):
        for base in ("GEMINI", "GROQ", "NVIDIA", "OPENROUTER"):
            monkeypatch.delenv(f"{base}_API_KEY_{index}", raising=False)
    monkeypatch.setattr(caption, "gemini_api_key", lambda: "")
    caption.reset_caption_circuit_breaker()
    yield
    caption.reset_caption_circuit_breaker()


def test_numbered_keys_merge_and_dedupe(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k1")
    monkeypatch.setenv("GROQ_API_KEY_2", "k2")
    monkeypatch.setenv("GROQ_API_KEY_3", "k1")
    monkeypatch.setenv("GROQ_API_KEY_5", "k5")
    assert provider_keys("groq") == ["k1", "k2", "k5"]


def test_comma_list_keys(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEYS", "a, b ,c")
    assert provider_keys("nvidia") == ["a", "b", "c"]


def test_429_rotates_to_next_key(monkeypatch, tmp_path):
    monkeypatch.setenv("GROQ_API_KEY", "dead-key")
    monkeypatch.setenv("GROQ_API_KEY_2", "live-key")
    image = tmp_path / "thumb.jpg"
    image.write_bytes(b"jpeg")
    seen_keys: list[str] = []

    def fake_post(model, path, tags_only=False, key=None):
        seen_keys.append(key)
        if key == "dead-key":
            raise caption.CaptionRequestError("HTTP 429", status_code=429)
        return '{"caption":"A face.","labels":[],"curiosity_types":["story"],"scroll_stoppers":[]}'

    monkeypatch.setattr(caption, "_post_model", fake_post)
    monkeypatch.setattr(caption, "CAPTION_CACHE_PATH", tmp_path / "cache.sqlite")
    described = caption.describe_thumbnail(image, video_id="vid-keys")
    assert described["caption"] == "A face."
    assert "live-key" in seen_keys


def test_breaker_cools_down_after_429(monkeypatch):
    from thumbnail_search import caption

    caption.reset_caption_circuit_breaker()
    model = caption.CaptionModel("gemini", "gemini-helium")
    exc = caption.CaptionRequestError("rate limited", status_code=429)
    caption._record_model_failure(model, exc, key_index=0)
    assert caption._model_is_dead(model, 0)
    # After the cooldown window passes the model+key is usable again.
    key = "gemini:gemini-helium:0"
    caption._DEAD_MODELS[key] = 0
    assert not caption._model_is_dead(model, 0)
    caption.reset_caption_circuit_breaker()


def test_job_summary_written_when_env_set(tmp_path, monkeypatch):
    from thumbnail_search.__main__ import _write_job_summary

    out = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(out))
    _write_job_summary("Caption uncaptioned thumbnails", {
        "result_summary": "Captioned 10, 5 remain.",
        "captioned": 10,
        "remaining": 5,
        "nested": {"ignored": True},
    })
    text = out.read_text()
    assert "Captioned 10, 5 remain." in text
    assert "**captioned**: 10" in text
    assert "nested" not in text


def test_job_summary_noop_without_env(monkeypatch):
    from thumbnail_search.__main__ import _write_job_summary

    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    _write_job_summary("x", {"a": 1})  # must not raise
