from datetime import date

from thumbnail_search.favorites import parse_favorites, resolve_entry
from thumbnail_search.updates import (
    favorite_uploads_to_keep,
    select_settled_outliers,
    thin_curiosity_report,
)


def test_favorites_parsing_skips_comments_and_blanks(tmp_path):
    path = tmp_path / "favorites.txt"
    path.write_text("# comment\n\nMark Rober\n@IShowSpeed\nhttps://www.youtube.com/@JohnnyHarris\n")
    assert parse_favorites(path) == [
        "Mark Rober",
        "@IShowSpeed",
        "https://www.youtube.com/@JohnnyHarris",
    ]


def test_ambiguous_name_is_not_guessed():
    def fetch_url(url):
        raise AssertionError(f"display name must not be fetched as a handle: {url}")

    result = resolve_entry(
        "Tuan Le",
        fetch_url=fetch_url,
        search=lambda query: [
            {"channel_id": "UC9ToDNiiWr_OHI81tTYLdOg", "title": "Tuan Le"},
            {"channel_id": "UCsLZ1pt1iylX_mySiat61uA", "title": "Tuan Le"},
        ],
    )
    assert result["status"] == "unresolved"
    assert result["channel_id"] is None
    assert result["handle"] is None
    assert result["uncertain"] is True
    assert "ambiguous" in result["reason"]


def test_favorite_uploads_are_all_kept():
    videos = [
        {"video_id": "a", "channel_id": "fav"},
        {"video_id": "b", "channel_id": "fav"},
        {"video_id": "c", "channel_id": "other"},
    ]
    kept = favorite_uploads_to_keep(videos, {"fav"}, {"b"})
    assert [video["video_id"] for video in kept] == ["a"]


def test_other_channels_wait_then_keep_only_above_cutoff():
    channel = [
        {"video_id": f"old{i}", "channel_id": "chan", "views": 100, "upload_date": f"2024010{i}"}
        for i in range(1, 8)
    ]
    pending = [
        {"video_id": "fresh", "channel_id": "chan", "views": 1000, "upload_date": "20241223"},
        {"video_id": "strong", "channel_id": "chan", "views": 400, "upload_date": "20241210"},
        {"video_id": "weak", "channel_id": "chan", "views": 110, "upload_date": "20241210"},
    ]
    keep, waiting, rejected = select_settled_outliers(
        pending,
        channel,
        cutoff=1.5,
        settle_days=3,
        today=date(2024, 12, 24),
    )
    assert [video["video_id"] for video in waiting] == ["fresh"]
    assert [video["video_id"] for video in keep] == ["strong"]
    assert [video["video_id"] for video in rejected] == ["weak"]


def test_thin_type_report_and_missing_key():
    missing = thin_curiosity_report(
        [{"curiosity_types": []}],
        key_available=False,
    )
    assert missing["checked"] is False
    assert "could not be checked" in missing["reason"]

    report = thin_curiosity_report(
        [
            {"curiosity_types": ["moment"]},
            {"curiosity_types": ["story", "result"]},
        ],
        key_available=True,
    )
    assert report["checked"] is True
    assert "novelty" in report["thin_types"]
    assert "transformation" in report["thin_types"]
    assert "moment" not in report["thin_types"]
