from thumbnail_search.caption import (
    CaptionParseError,
    _extract_text,
    _parse_caption_payload,
    describe_thumbnail,
    get_cached_caption,
)
from thumbnail_search import caption


def test_extract_text_skips_reasoning_part_and_keeps_json():
    payload = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "thought": True,
                            "text": "The user wants a description and labels for the provided YouTube thumbnail. 1. Analyze the image:",
                        },
                        {
                            "text": '{"caption":"A shocked face beside a chart.","labels":["shocked face"],"curiosity_types":["story"],"scroll_stoppers":["face"]}'
                        },
                    ]
                }
            }
        ]
    }
    text = _extract_text(payload)
    parsed = _parse_caption_payload(text)
    assert "The user wants" not in text
    assert parsed["caption"] == "A shocked face beside a chart."
    assert parsed["labels"] == ["shocked face"]
    assert parsed["curiosity_types"] == ["story"]
    assert parsed["scroll_stoppers"] == ["face"]


def test_parse_extracts_json_from_fenced_or_prefixed_text():
    parsed = _parse_caption_payload(
        'Notes first.\n```json\n{"caption":"Cash on a table.","labels":["money"]}\n```'
    )
    assert parsed["caption"] == "Cash on a table."
    assert parsed["labels"] == ["money"]


def test_response_without_json_does_not_store_raw_text(monkeypatch, tmp_path):
    monkeypatch.setattr(caption, "CAPTION_CACHE_PATH", tmp_path / "captions.sqlite")
    monkeypatch.setattr(caption, "gemini_api_key", lambda: "test-key")
    monkeypatch.setattr(
        caption,
        "_post_model",
        lambda model, path, tags_only=False, key=None: "The user wants a description and labels for the provided YouTube thumbnail. 1. Analyze the image:",
    )
    image = tmp_path / "thumb.jpg"
    image.write_bytes(b"jpeg")
    try:
        describe_thumbnail(image, video_id="bad1")
    except CaptionParseError:
        pass
    else:
        raise AssertionError("expected CaptionParseError")
    assert get_cached_caption("bad1") is None
