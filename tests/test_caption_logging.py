import logging
import re
from pathlib import Path

import httpx
import numpy as np
import pytest

from thumbnail_search import caption, config
from thumbnail_search.caption import CaptionRequestError, redact_secrets
from thumbnail_search.pipeline import caption_indexed_thumbnails, row_needs_caption
from thumbnail_search.store import fetch_videos, reset_connection, write_records

SECRET = "AIzaSyTESTKEY_should_not_leak_123456"
ATTEMPT_RE = re.compile(
    r"^caption attempt video_id=(?P<video_id>\S+) elapsed_s=(?P<elapsed>\d+\.\d{3}) "
    r"download_failed=(?P<download>true|false) gemini_failed=(?P<gemini>true|false) "
    r"empty_tags=(?P<empty>true|false) "
    r"model=(?P<model>\S+) tried=(?P<tried>\S+)(?: reason=(?P<reason>.*))?$"
)


def _embedding(seed: int) -> list[float]:
    rng = np.random.default_rng(seed)
    vector = rng.normal(size=config.EMBED_DIM).astype(np.float32)
    vector /= np.linalg.norm(vector)
    return vector.tolist()


def _record(video_id: str, seed: int) -> dict:
    return {
        "video_id": video_id,
        "title": video_id,
        "channel": "channel",
        "channel_id": "UC123",
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "views": 10,
        "upload_date": "20240101",
        "duration": 10,
        "language": "en",
        "category": "1",
        "subscriber_count": 10,
        "ocr_text": "",
        "caption": "",
        "labels": [],
        "curiosity_types": [],
        "scroll_stoppers": [],
        "outlier_score": 1.0,
        "source": "test",
        "embedding": _embedding(seed),
    }


def _prepare_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, video_ids: list[str]) -> Path:
    data_dir = tmp_path / "data"
    thumb_dir = data_dir / "thumbnails"
    thumb_dir.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", data_dir / "lancedb")
    monkeypatch.setattr(config, "THUMBNAIL_DIR", thumb_dir)
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "")
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 100000)
    monkeypatch.setattr(config, "CAPTION_BATCH_SIZE", 4)
    monkeypatch.setattr("thumbnail_search.pipeline.CAPTION_BATCH_SIZE", 4)
    monkeypatch.setattr(caption, "CAPTION_CACHE_PATH", tmp_path / "captions.sqlite")
    reset_connection()
    write_records(
        [_record(video_id, index) for index, video_id in enumerate(video_ids, start=1)],
        overwrite=True,
    )
    for video_id in video_ids:
        (thumb_dir / f"{video_id}.jpg").write_bytes(b"jpeg-fixture")
    monkeypatch.setattr(
        "thumbnail_search.caption.vision_status",
        lambda: {"available": True, "provider": "gemini", "model": "gemma-4-26b-a4b-it"},
    )
    monkeypatch.setattr(
        "thumbnail_search.download.thumbnail_path",
        lambda video_id, directory=thumb_dir: thumb_dir / f"{video_id}.jpg",
    )
    return thumb_dir


def _attempt_messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "thumbnail_search.caption" and record.getMessage().startswith("caption attempt")
    ]


def _parse_attempt(message: str) -> dict[str, str]:
    match = ATTEMPT_RE.match(message)
    assert match, message
    return match.groupdict()


def _enable_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(caption, "gemini_api_key", lambda: SECRET)
    monkeypatch.setattr(caption, "groq_api_key", lambda: "")
    monkeypatch.setattr(caption, "nvidia_api_key", lambda: "")
    monkeypatch.setattr(caption, "openrouter_api_key", lambda: "")
    monkeypatch.setattr(caption, "GEMINI_MAX_RETRIES", 2)
    monkeypatch.setattr(caption.time, "sleep", lambda _seconds: None)


def _gemini_model_count() -> int:
    return sum(1 for model in caption.CAPTION_CHAIN if model.provider == "gemini")


def _request(secret: str = SECRET) -> httpx.Request:
    return httpx.Request(
        "POST",
        f"https://generativelanguage.googleapis.com/v1beta/models/gemma:generateContent?key={secret}",
        headers={"x-goog-api-key": secret},
    )


def _json_response(text: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={"candidates": [{"content": {"parts": [{"text": text}]}}]},
        request=_request(),
    )


def test_redact_secrets_removes_keys_from_messages_and_urls(monkeypatch):
    monkeypatch.setattr(caption, "gemini_api_key", lambda: SECRET)
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "r2-secret-value")
    leaked = (
        f"POST https://example.test/models?key={SECRET}&other=1 "
        f"x-goog-api-key: {SECRET}\nBearer {SECRET} r2-secret-value"
    )
    redacted = redact_secrets(leaked)
    assert SECRET not in redacted
    assert "r2-secret-value" not in redacted
    assert "?key=[REDACTED]" in redacted
    assert "x-goog-api-key: [REDACTED]" in redacted
    assert "Bearer [REDACTED]" in redacted
    assert "\n" not in redacted


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("timeout", "timeout"),
        ("transport", "transport error"),
        ("http400", "HTTP 400"),
        ("http503", "HTTP 503"),
        ("no-candidates", "empty or unreadable response"),
        ("not-json", "empty or unreadable response"),
        ("no-caption-json", "empty or unreadable response"),
    ],
)
def test_caption_job_logs_gemini_failure_reason(tmp_path, monkeypatch, caplog, kind, reason):
    _prepare_store(tmp_path, monkeypatch, ["vid1"])
    _enable_gemini(monkeypatch)
    calls = {"count": 0}

    def fake_post(*_args, **_kwargs):
        calls["count"] += 1
        if kind == "timeout":
            raise httpx.ReadTimeout(f"timed out key={SECRET}", request=_request())
        if kind == "transport":
            raise httpx.ConnectError(f"connection failed key={SECRET}")
        if kind == "http400":
            return httpx.Response(400, text=f"bad key={SECRET}", request=_request())
        if kind == "http503":
            return httpx.Response(503, text=f"unavailable key={SECRET}", request=_request())
        if kind == "no-candidates":
            return httpx.Response(200, json={"candidates": []}, request=_request())
        if kind == "not-json":
            return httpx.Response(200, content=b"not-json", request=_request())
        return _json_response("The model wrote prose instead of caption JSON.")

    monkeypatch.setattr(caption.httpx, "post", fake_post)
    with caplog.at_level(logging.WARNING, logger="thumbnail_search.caption"):
        summary = caption_indexed_thumbnails(limit=1, only_unfinished=True)

    assert summary["caption_failures"] == 1
    assert summary["captioned_now"] == 0
    messages = _attempt_messages(caplog)
    assert len(messages) == 1
    parsed = _parse_attempt(messages[0])
    assert parsed["video_id"] == "vid1"
    assert float(parsed["elapsed"]) >= 0
    assert parsed["download"] == "false"
    assert parsed["gemini"] == "true"
    assert parsed["empty"] == "false"
    assert parsed["reason"].startswith(reason)
    assert SECRET not in messages[0]
    assert "r2-secret-value" not in messages[0]
    if kind in {"http503", "timeout", "transport"}:
        assert calls["count"] == _gemini_model_count() * 2
    else:
        assert calls["count"] == _gemini_model_count()
    stored = fetch_videos(["vid1"])
    assert stored["vid1"]["caption"] == ""
    assert row_needs_caption(stored["vid1"]) is True
    reset_connection()


def test_caption_job_logs_exception_message_without_secrets(tmp_path, monkeypatch, caplog):
    _prepare_store(tmp_path, monkeypatch, ["vid1"])
    _enable_gemini(monkeypatch)

    def fake_post(*_args, **_kwargs):
        raise RuntimeError(f"model backend exploded near {SECRET} url=?key={SECRET}")

    monkeypatch.setattr(caption.httpx, "post", fake_post)
    with caplog.at_level(logging.WARNING, logger="thumbnail_search.caption"):
        summary = caption_indexed_thumbnails(limit=1, only_unfinished=True)

    assert summary["caption_failures"] == 1
    message = _attempt_messages(caplog)[0]
    parsed = _parse_attempt(message)
    assert parsed["gemini"] == "true"
    assert parsed["empty"] == "false"
    assert "model backend exploded" in parsed["reason"]
    assert SECRET not in message
    assert "[REDACTED]" in parsed["reason"]
    reset_connection()


def test_caption_job_logs_download_failure(tmp_path, monkeypatch, caplog):
    thumb_dir = _prepare_store(tmp_path, monkeypatch, ["vid1"])
    (thumb_dir / "vid1.jpg").unlink()

    def fail_download(video_id, directory=thumb_dir, timeout=20.0):
        raise AssertionError("download_thumbnail should be patched")

    monkeypatch.setattr("thumbnail_search.download.download_thumbnail", lambda *args, **kwargs: None)
    monkeypatch.setattr(caption.httpx, "post", fail_download)
    with caplog.at_level(logging.WARNING, logger="thumbnail_search.caption"):
        summary = caption_indexed_thumbnails(limit=1, only_unfinished=True)

    assert summary["caption_failures"] == 1
    assert summary["captioned_now"] == 0
    parsed = _parse_attempt(_attempt_messages(caplog)[0])
    assert parsed["video_id"] == "vid1"
    assert float(parsed["elapsed"]) >= 0
    assert parsed["download"] == "true"
    assert parsed["gemini"] == "false"
    assert parsed["empty"] == "false"
    assert parsed["reason"] == "thumbnail download failed"
    reset_connection()


def test_empty_tags_are_logged_separately_from_failures(tmp_path, monkeypatch, caplog):
    _prepare_store(tmp_path, monkeypatch, ["vid1"])
    _enable_gemini(monkeypatch)
    ticks = iter([10.0, 12.25])
    monkeypatch.setattr("thumbnail_search.pipeline.time.perf_counter", lambda: next(ticks))

    def fake_post(*_args, **_kwargs):
        return _json_response(
            '{"caption":"A face beside a chart.","labels":["chart"],"curiosity_types":[],"scroll_stoppers":[]}'
        )

    monkeypatch.setattr(caption.httpx, "post", fake_post)
    with caplog.at_level(logging.WARNING, logger="thumbnail_search.caption"):
        summary = caption_indexed_thumbnails(limit=1, only_unfinished=True)

    assert summary["caption_failures"] == 0
    assert summary["captioned_now"] == 1
    assert summary["tagged_now"] == 0
    message = _attempt_messages(caplog)[0]
    parsed = _parse_attempt(message)
    assert message == (
        "caption attempt video_id=vid1 elapsed_s=2.250 "
        "download_failed=false gemini_failed=false empty_tags=true "
        "model=gemini-helium tried=gemini-helium "
        "reason=caption returned with no curiosity types or scroll stoppers"
    )
    assert parsed["gemini"] == "false"
    assert parsed["empty"] == "true"
    stored = fetch_videos(["vid1"])
    assert stored["vid1"]["caption"] == "A face beside a chart."
    assert stored["vid1"]["curiosity_types"] == []
    assert stored["vid1"]["scroll_stoppers"] == []
    assert row_needs_caption(stored["vid1"]) is True
    assert SECRET not in message
    reset_connection()


@pytest.mark.parametrize(
    ("payload", "curiosity", "stoppers"),
    [
        (
            '{"caption":"A face.","labels":[],"curiosity_types":["story"],"scroll_stoppers":[]}',
            ["story"],
            [],
        ),
        (
            '{"caption":"A face.","labels":[],"curiosity_types":[],"scroll_stoppers":["face"]}',
            [],
            ["face"],
        ),
    ],
)
def test_caption_with_either_tag_list_is_not_an_empty_tag_result(
    tmp_path, monkeypatch, caplog, payload, curiosity, stoppers
):
    _prepare_store(tmp_path, monkeypatch, ["vid1"])
    _enable_gemini(monkeypatch)
    monkeypatch.setattr(caption.httpx, "post", lambda *_args, **_kwargs: _json_response(payload))
    with caplog.at_level(logging.INFO, logger="thumbnail_search.caption"):
        summary = caption_indexed_thumbnails(limit=1, only_unfinished=True)

    assert summary["caption_failures"] == 0
    assert summary["tagged_now"] == 1
    parsed = _parse_attempt(_attempt_messages(caplog)[0])
    assert parsed["download"] == "false"
    assert parsed["gemini"] == "false"
    assert parsed["empty"] == "false"
    assert parsed["reason"] is None
    stored = fetch_videos(["vid1"])
    assert stored["vid1"]["curiosity_types"] == curiosity
    assert stored["vid1"]["scroll_stoppers"] == stoppers
    assert row_needs_caption(stored["vid1"]) is False
    reset_connection()


def test_post_gemini_classifies_timeout_without_including_the_request(monkeypatch, tmp_path):
    monkeypatch.setattr(caption, "gemini_api_key", lambda: SECRET)
    monkeypatch.setattr(caption, "GEMINI_MAX_RETRIES", 2)
    monkeypatch.setattr(caption.time, "sleep", lambda _seconds: None)
    image = tmp_path / "thumb.jpg"
    image.write_bytes(b"jpeg-fixture")

    def fake_post(*_args, **_kwargs):
        raise httpx.ReadTimeout(f"timed out {SECRET}", request=_request())

    monkeypatch.setattr(caption.httpx, "post", fake_post)
    with pytest.raises(CaptionRequestError) as caught:
        caption._post_gemini(image)
    assert str(caught.value) == "timeout"
    assert SECRET not in str(caught.value)
