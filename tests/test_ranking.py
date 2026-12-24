from thumbnail_search.ranking import (
    diversify_channels,
    exact_text_match,
    matched_ocr_terms,
    merge_hybrid_results,
    token_text_match,
)
from thumbnail_search.synonyms import expand_query


def test_exact_text_match_ignores_spacing_and_case():
    assert exact_text_match("NEVERGONNA GIVEYOU UP", "never gonna")
    assert exact_text_match("BLACK CAT", "black cat")
    assert not exact_text_match("a dog on a couch", "black cat")


def test_token_text_match_requires_all_tokens():
    assert token_text_match("the black cat sits", "black cat")
    assert not token_text_match("the black dog sits", "black cat")


def test_exact_ocr_match_is_boosted_above_image_only_hit():
    image_hits = [
        {
            "video_id": "img",
            "ocr_text": "unrelated",
            "image_score": 0.42,
            "text_score": 0.0,
            "title": "image hit",
        },
        {
            "video_id": "ocr",
            "ocr_text": "WINNER WINNER",
            "image_score": 0.20,
            "text_score": 0.0,
            "title": "ocr hit",
        },
    ]
    text_hits = [
        {
            "video_id": "ocr",
            "ocr_text": "WINNER WINNER",
            "image_score": 0.20,
            "text_score": 12.0,
            "title": "ocr hit",
        }
    ]
    ranked = merge_hybrid_results("winner winner", image_hits, text_hits, limit=5)
    assert ranked[0]["video_id"] == "ocr"
    assert ranked[0]["match"] == "both"
    assert "ocr" in ranked[0]["match_reasons"]
    assert ranked[0]["exact_text_match"] is True
    assert ranked[0]["score"] > ranked[1]["score"]
    assert "WINNER" in ranked[0]["matched_terms"]


def test_synonyms_expand_before_after_queries():
    variants = expand_query("before and after split")
    assert "transformation" in variants
    assert "split" in variants


def test_channel_diversify_round_robins():
    rows = [
        {"video_id": "a1", "channel_id": "a"},
        {"video_id": "a2", "channel_id": "a"},
        {"video_id": "b1", "channel_id": "b"},
        {"video_id": "a3", "channel_id": "a"},
    ]
    diversified = diversify_channels(rows)
    assert [row["video_id"] for row in diversified[:3]] == ["a1", "b1", "a2"]


def test_matched_ocr_terms_returns_highlight_words():
    assert matched_ocr_terms("BEFORE AFTER split", "before after") == ["BEFORE", "AFTER"]
