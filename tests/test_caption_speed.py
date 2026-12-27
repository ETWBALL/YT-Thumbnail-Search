"""Caption speed: circuit breaker, tags-only parse, unfinished filter."""

from __future__ import annotations

from thumbnail_search.caption import (
    CaptionModel,
    CaptionRequestError,
    _model_is_dead,
    _parse_caption_payload,
    _record_model_failure,
    reset_caption_circuit_breaker,
)
from thumbnail_search.pipeline import UNFINISHED_CLAUSE


def test_circuit_breaker_opens_on_429():
    reset_caption_circuit_breaker()
    model = CaptionModel("gemini", "test-model")
    assert not _model_is_dead(model)
    _record_model_failure(model, CaptionRequestError("HTTP 429", status_code=429))
    assert _model_is_dead(model)
    reset_caption_circuit_breaker()
    assert not _model_is_dead(model)


def test_circuit_breaker_opens_after_three_failures():
    reset_caption_circuit_breaker()
    model = CaptionModel("nvidia", "test-model")
    for _ in range(2):
        _record_model_failure(model, CaptionRequestError("HTTP 503", status_code=503))
    assert not _model_is_dead(model)
    _record_model_failure(model, CaptionRequestError("HTTP 503", status_code=503))
    assert _model_is_dead(model)
    reset_caption_circuit_breaker()


def test_tags_only_parse_allows_empty_caption():
    parsed = _parse_caption_payload(
        '{"labels":["chart"],"curiosity_types":["story"],"scroll_stoppers":["face"]}',
        tags_only=True,
    )
    assert parsed["caption"] == ""
    assert parsed["curiosity_types"] == ["story"]
    assert parsed["scroll_stoppers"] == ["face"]


def test_unfinished_clause_covers_caption_and_tags():
    assert "caption" in UNFINISHED_CLAUSE
    assert "curiosity_types" in UNFINISHED_CLAUSE
    assert "scroll_stoppers" in UNFINISHED_CLAUSE
