from thumbnail_search.caption import _prompt
from thumbnail_search.filters import apply_filters
from thumbnail_search.tag_config import (
    curiosity_slugs,
    parse_filter_slugs,
    scroll_stopper_slugs,
)


def test_prompt_and_filters_read_config_slugs():
    prompt = _prompt()
    for slug in curiosity_slugs():
        assert slug in prompt
    for slug in scroll_stopper_slugs():
        assert slug in prompt
    assert parse_filter_slugs("moment,story", curiosity_slugs(), "curiosity_type") == ["moment", "story"]


def test_unknown_filter_slug_is_rejected():
    try:
        parse_filter_slugs("not-a-real-slug", curiosity_slugs(), "curiosity_type")
    except ValueError as exc:
        assert "curiosity_type" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_tag_filters_match_any_within_group_and_across_groups():
    rows = [
        {
            "video_id": "a",
            "curiosity_types": ["moment"],
            "scroll_stoppers": ["face", "money"],
        },
        {
            "video_id": "b",
            "curiosity_types": ["story", "novelty"],
            "scroll_stoppers": ["bright_colors"],
        },
        {
            "video_id": "c",
            "curiosity_types": ["transformation"],
            "scroll_stoppers": ["face"],
        },
        {
            "video_id": "d",
            "curiosity_types": [],
            "scroll_stoppers": [],
        },
    ]
    any_curiosity = apply_filters(rows, {"curiosity_type": "moment,story"})
    assert [row["video_id"] for row in any_curiosity] == ["a", "b"]

    both_groups = apply_filters(rows, {"curiosity_type": "moment,story", "scroll_stopper": "face"})
    assert [row["video_id"] for row in both_groups] == ["a"]
