"""General search-quality batch: operators, blended sort, relevance eval."""

from __future__ import annotations

import pytest

from thumbnail_search.filters import apply_sort, blended_scores
from thumbnail_search.query_parse import (
    apply_query_constraints,
    merge_parsed_filters,
    parse_query,
    row_matches_query,
)
from thumbnail_search.relevance_eval import evaluate, ndcg_at_k, precision_at_k


def test_parse_query_operators():
    parsed = parse_query('shocked face "$1M" ocr:free title:challenge type:story stopper:face -cartoon')
    assert parsed.text == "shocked face"
    assert parsed.exact_phrases == ["$1M"]
    assert parsed.field_terms == {"ocr": ["free"], "title": ["challenge"]}
    assert parsed.exclude_terms == ["cartoon"]
    assert parsed.filters == {"curiosity_type": "story", "scroll_stopper": "face"}
    assert "shocked face" in parsed.search_text
    assert "$1M" in parsed.search_text


def test_parse_query_channel_quoted_and_unknown_field():
    parsed = parse_query('channel:"Some Channel" ratio:16:9')
    assert parsed.field_terms == {"channel": ["Some Channel"]}
    assert "ratio:16:9" in parsed.text


def test_channel_operator_matches_handle_not_a_shared_display_name():
    parsed = parse_query("channel:@itsdevanna")
    right = {
        "channel": "DevAnna",
        "channel_id": "UCdev",
        "channel_handle": "@itsdevanna",
        "ocr_text": "",
    }
    wrong = {
        "channel": "DevAnna",
        "channel_id": "UCother",
        "channel_handle": "@otherdevanna",
        "ocr_text": "",
    }
    assert row_matches_query(right, parsed) is True
    assert row_matches_query(wrong, parsed) is False


def test_operator_only_query_has_no_search_text():
    parsed = parse_query("type:story stopper:large_face")
    assert parsed.search_text == ""
    assert parsed.filters == {
        "curiosity_type": "story",
        "scroll_stopper": "large_face",
    }


def test_query_constraints_filter_rows():
    rows = [
        {"video_id": "a", "ocr_text": "FREE $1M", "title": "Challenge", "caption": "", "labels": []},
        {"video_id": "b", "ocr_text": "FREE", "title": "Challenge", "caption": "", "labels": []},
        {"video_id": "c", "ocr_text": "FREE $1M cartoon", "title": "Challenge", "caption": "", "labels": []},
    ]
    parsed = parse_query('"$1M" ocr:free title:challenge -cartoon')
    assert [row["video_id"] for row in apply_query_constraints(rows, parsed)] == ["a"]


def test_merge_parsed_filters_unions_slugs():
    parsed = parse_query("type:story")
    merged = merge_parsed_filters({"curiosity_type": "moment", "min_outlier": 2}, parsed)
    assert merged == {"curiosity_type": "moment,story", "min_outlier": 2}


def test_blended_sort_balances_relevance_and_outlier():
    rows = [
        {"video_id": "relevant", "score": 1.0, "outlier_score": 1.0},
        {"video_id": "viral_irrelevant", "score": 0.1, "outlier_score": 50.0},
        {"video_id": "both", "score": 0.8, "outlier_score": 5.0},
    ]
    ordered = apply_sort([dict(row) for row in rows], "blend")
    assert ordered[0]["video_id"] in {"relevant", "both"}
    assert ordered[-1]["video_id"] == "viral_irrelevant"
    assert all("blended_score" in row for row in ordered)


def test_blended_scores_missing_outlier_is_neutral_not_zero():
    rows = blended_scores([{"video_id": "a", "score": 1.0, "outlier_score": None}])
    assert rows[0]["blended_score"] == pytest.approx(0.7 + 0.3 * 0.25)


def test_relevance_metrics():
    ranked = ["a", "b", "c", "d"]
    relevant = {"b", "d"}
    assert precision_at_k(ranked, relevant, 2) == pytest.approx(0.5)
    assert 0 < ndcg_at_k(ranked, relevant, 4) < 1


def test_evaluate_skips_unjudged_and_averages():
    queries = [
        {"query": "judged", "relevant": ["a", "c"]},
        {"query": "unjudged", "relevant": []},
    ]

    def fake_search(query, **kwargs):
        return {"results": [{"video_id": "a"}, {"video_id": "b"}, {"video_id": "c"}]}

    result = evaluate(queries, fake_search, k=3)
    assert result["judged_queries"] == 1
    assert result["unjudged_queries"] == ["unjudged"]
    assert result["precision_at_k"] == pytest.approx(2 / 3, abs=1e-4)
    assert result["recall_at_k"] == pytest.approx(1.0)
    assert result["mrr"] == pytest.approx(1.0)
