from pathlib import Path

from thumbnail_search.channels import (
    merge_tracked_channels,
    normalize_tier,
    parse_channels,
    resolve_channels,
)
from thumbnail_search.updates import favorite_uploads_to_keep, other_uploads_to_queue

HEADER = "tier,channel_name,handle,channel_id,category\n"


def _write_registry(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "channels.csv"
    path.write_text(HEADER + body, encoding="utf-8")
    return path


def test_normalize_tier_labels_and_slugs():
    assert normalize_tier("Tier 1 - Big shots") == "tier1"
    assert normalize_tier("Tier 2 - Outlier engines") == "tier2"
    assert normalize_tier("Tier 3 - Small breakout scouts") == "tier3"
    assert normalize_tier("Niche favorites expansion") == "niche"
    assert normalize_tier("tier1") == "tier1"
    assert normalize_tier("niche") == "niche"


def test_parse_channels_skips_blank_rows_and_bad_ids(tmp_path):
    path = _write_registry(
        tmp_path,
        "tier1,Big One,@BigOne,UCaaaaaaaaaaaaaaaaaaaaaa,Entertainment\n"
        "\n"
        "tier2,No Id Yet,@NoIdYet,not-a-channel-id,Education\n",
    )
    entries = parse_channels(path)
    assert [entry["channel_name"] for entry in entries] == ["Big One", "No Id Yet"]
    assert entries[0]["channel_id"] == "UCaaaaaaaaaaaaaaaaaaaaaa"
    assert entries[1]["channel_id"] == ""


def test_parse_channels_missing_file_is_empty(tmp_path):
    assert parse_channels(tmp_path / "nope.csv") == []


def test_resolve_channels_groups_tiers_and_reports_unresolved(tmp_path):
    path = _write_registry(
        tmp_path,
        "Tier 1 - Big shots,Big One,@BigOne,,Entertainment\n"
        "Tier 2 - Outlier engines,Engine,,UCbbbbbbbbbbbbbbbbbbbbbb,Education\n"
        "Tier 3 - Small breakout scouts,Ghost Channel,,,Comedy\n"
        "Niche favorites expansion,Niche One,,UCcccccccccccccccccccccc,Business\n",
    )

    def fake_fetch(url):
        if url.endswith("/@BigOne"):
            return {"channel_id": "UCdddddddddddddddddddddd", "title": "Big One", "reason": None}
        return {"channel_id": None, "title": None, "reason": f"HTTP 404 for {url}"}

    registry = resolve_channels(
        path,
        tmp_path / "channels_cache.json",
        fetch_url=fake_fetch,
        search=lambda query: [],
    )

    assert registry["by_tier"]["tier1"] == ["UCdddddddddddddddddddddd"]
    assert registry["by_tier"]["tier2"] == ["UCbbbbbbbbbbbbbbbbbbbbbb"]
    assert registry["by_tier"]["tier3"] == []
    assert registry["by_tier"]["niche"] == ["UCcccccccccccccccccccccc"]
    # Tier 1 + niche keep all; Tier 2 + Tier 3 take the outlier path.
    assert set(registry["keep_all_ids"]) == {
        "UCdddddddddddddddddddddd",
        "UCcccccccccccccccccccccc",
    }
    assert registry["outlier_ids"] == ["UCbbbbbbbbbbbbbbbbbbbbbb"]
    assert [row["channel_name"] for row in registry["unresolved"]] == ["Ghost Channel"]


def test_resolve_channels_falls_back_from_handle_to_exact_name(tmp_path):
    path = _write_registry(
        tmp_path,
        "tier1,Ryan Example,@RyanExample,,Entertainment\n",
    )
    registry = resolve_channels(
        path,
        tmp_path / "cache.json",
        fetch_url=lambda url: {"channel_id": None, "title": None, "reason": "HTTP 404"},
        search=lambda query: (
            [{"channel_id": "UCeeeeeeeeeeeeeeeeeeeeee", "title": "Ryan Example"}]
            if query == "Ryan Example"
            else []
        ),
    )
    assert registry["by_tier"]["tier1"] == ["UCeeeeeeeeeeeeeeeeeeeeee"]
    assert registry["unresolved"] == []


def test_resolve_channels_dedupes_ids_under_first_tier(tmp_path):
    path = _write_registry(
        tmp_path,
        "tier1,Same Channel,,UCaaaaaaaaaaaaaaaaaaaaaa,Entertainment\n"
        "tier2,Same Channel Again,,UCaaaaaaaaaaaaaaaaaaaaaa,Education\n",
    )
    registry = resolve_channels(path, tmp_path / "cache.json")
    assert registry["channel_ids"] == ["UCaaaaaaaaaaaaaaaaaaaaaa"]
    assert registry["by_tier"]["tier1"] == ["UCaaaaaaaaaaaaaaaaaaaaaa"]
    assert registry["by_tier"]["tier2"] == []


def test_merge_tracked_channels_dedupes_against_existing():
    existing = ["UCexisting1", "UCshared"]
    favorites = ["UCfav", "UCshared"]
    registry = ["UCshared", "UCnew1", "UCnew2"]
    assert merge_tracked_channels(existing, favorites, registry) == [
        "UCexisting1",
        "UCshared",
        "UCfav",
        "UCnew1",
        "UCnew2",
    ]


def test_keep_all_vs_outlier_selection():
    videos = [
        {"video_id": "v1", "channel_id": "tier1-id"},
        {"video_id": "v2", "channel_id": "niche-id"},
        {"video_id": "v3", "channel_id": "tier2-id"},
        {"video_id": "v4", "channel_id": "tier3-id"},
    ]
    keep_all_ids = {"tier1-id", "niche-id"}
    kept = favorite_uploads_to_keep(videos, keep_all_ids, known_ids=set())
    queued = other_uploads_to_queue(videos, keep_all_ids, known_ids=set(), pending_ids=set())
    assert [video["video_id"] for video in kept] == ["v1", "v2"]
    assert [video["video_id"] for video in queued] == ["v3", "v4"]


def test_repo_registry_is_well_formed():
    registry_path = Path(__file__).resolve().parents[1] / "channels.csv"
    entries = parse_channels(registry_path)
    assert len(entries) == 782
    tiers = {}
    for entry in entries:
        tiers[entry["tier"]] = tiers.get(entry["tier"], 0) + 1
    assert tiers == {"tier1": 130, "tier2": 350, "tier3": 182, "niche": 120}
    ids = [entry["channel_id"] for entry in entries if entry["channel_id"]]
    assert len(ids) == len(set(ids))
