from pathlib import Path

import httpx

from thumbnail_search import caption
from thumbnail_search.caption import describe_thumbnail, vision_status


def test_missing_gemini_key_leaves_caption_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(caption, "gemini_api_key", lambda: "")
    monkeypatch.setattr(caption, "groq_api_key", lambda: "")
    monkeypatch.setattr(caption, "nvidia_api_key", lambda: "")
    monkeypatch.setattr(caption, "openrouter_api_key", lambda: "")
    image = tmp_path / "thumb.jpg"
    image.write_bytes(b"not-a-real-jpeg")
    described = describe_thumbnail(image, video_id="abc123")
    assert described["caption"] == ""
    assert described["labels"] == []
    assert described["curiosity_types"] == []
    assert described["scroll_stoppers"] == []
    status = vision_status()
    assert status["available"] is False
    assert "GEMINI_API_KEY" in status["reason"]
    assert status["model"] == "qwen-3.8-27b"


def test_caption_cache_avoids_second_request(monkeypatch, tmp_path):
    monkeypatch.setattr(caption, "CAPTION_CACHE_PATH", tmp_path / "captions.sqlite")
    monkeypatch.setattr(caption, "gemini_api_key", lambda: "test-key")
    calls = {"count": 0}

    def fake_post(model, path: Path, tags_only: bool = False, key=None) -> str:
        calls["count"] += 1
        return (
            '{"caption":"A shocked face beside a chart.","labels":["shocked face","chart","not-a-label"],'
            '"curiosity_types":["story","not-a-type"],"scroll_stoppers":["strong_emotion","face"]}'
        )

    monkeypatch.setattr(caption, "_post_model", fake_post)
    image = tmp_path / "thumb.jpg"
    image.write_bytes(b"jpeg")
    first = describe_thumbnail(image, video_id="vid1")
    second = describe_thumbnail(image, video_id="vid1")
    assert first["caption"] == "A shocked face beside a chart."
    assert first["labels"] == ["shocked face", "chart"]
    assert first["curiosity_types"] == ["story"]
    assert first["scroll_stoppers"] == ["strong_emotion", "face"]
    assert second == first
    assert calls["count"] == 1


def test_gemini_retries_503_then_succeeds(monkeypatch, tmp_path):
    monkeypatch.setattr(caption, "gemini_api_key", lambda: "test-key")
    monkeypatch.setattr(caption.time, "sleep", lambda _seconds: None)
    image = tmp_path / "thumb.jpg"
    image.write_bytes(b"jpeg")
    responses = [
        httpx.Response(503, request=httpx.Request("POST", "https://example.test")),
        httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": '{"caption":"Cash on a table.","labels":["money"]}'}]}}
                ]
            },
            request=httpx.Request("POST", "https://example.test"),
        ),
    ]

    def fake_post(*_args, **_kwargs):
        return responses.pop(0)

    monkeypatch.setattr(caption.httpx, "post", fake_post)
    text = caption._post_gemini(image)
    assert "Cash on a table." in text
    assert responses == []
