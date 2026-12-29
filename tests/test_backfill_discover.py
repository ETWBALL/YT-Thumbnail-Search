from __future__ import annotations

import csv

from thumbnail_search.backfill import backfill_thumbnails, entry_to_video
from thumbnail_search.discover import build_queries, discover_channels

OLD = "20200101"


def _video(video_id, channel_id, views, upload_date=OLD):
    return {
        "video_id": video_id,
        "title": f"title {video_id}",
        "channel": "Chan",
        "channel_id": channel_id,
        "channel_handle": None,
        "views": views,
        "upload_date": upload_date,
        "duration": 600,
        "language": None,
        "category": "Education",
        "subscriber_count": None,
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "source": "backfill",
    }


def _entry(tier, channel_id):
    return {"tier": tier, "channel_name": "Chan", "handle": "@chan",
            "channel_id": channel_id, "category": "Education"}


def test_entry_to_video_maps_flat_entry():
    video = entry_to_video(
        {"id": "abcdefghijk", "title": "T", "duration": 61.0, "view_count": 123,
         "timestamp": 1577836800, "channel_follower_count": 999},
        _entry("tier1", "UC" + "a" * 22),
    )
    assert video["video_id"] == "abcdefghijk"
    assert video["views"] == 123
    assert video["duration"] == 61
    assert video["upload_date"] == "20200101"
    assert video["thumbnail_url"].endswith("/abcdefghijk/hqdefault.jpg")
    assert entry_to_video({"id": "short"}, _entry("tier1", "UC" + "a" * 22)) is None


def test_backfill_dedupe_tiers_and_cap():
    keep_id, out_id = "UC" + "a" * 22, "UC" + "b" * 22
    entries = [_entry("tier1", keep_id), _entry("tier3", out_id), _entry("tier2", "")]
    catalog = {
        keep_id: [_video("keep0000001", keep_id, 10), _video("known000001", keep_id, 10)],
        # 6 baseline videos at 100 views + one 100x outlier, all old/settled.
        out_id: [_video(f"base000000{i}", out_id, 100) for i in range(6)]
        + [_video("outlier0001", out_id, 10000)],
    }
    indexed = {}

    def fake_index(videos):
        indexed["videos"] = videos
        return {"indexed_now": len(videos), "deferred_for_time": []}

    summary = backfill_thumbnails(
        limit=2,
        per_channel=50,
        fetch=lambda entry, per: catalog[entry["channel_id"]],
        entries=entries,
        known_ids={"known000001"},
        channel_context=lambda cid: [],
        index_fn=fake_index,
    )
    assert summary["candidates"] == 9
    assert summary["already_known"] == 1
    assert summary["channels_skipped_no_id"] == 1
    assert summary["keep_all_kept"] == 1
    assert summary["outlier_kept"] == 1  # baselines rejected below cutoff
    assert summary["rejected_below_cutoff"] == 6
    assert summary["kept"] == 2
    assert summary["indexed_now"] == 2
    assert {v["video_id"] for v in indexed["videos"]} == {"keep0000001", "outlier0001"}


def test_backfill_cap_defers_and_fetch_errors_tolerated():
    keep_id, bad_id = "UC" + "a" * 22, "UC" + "c" * 22
    entries = [_entry("niche", keep_id), _entry("tier1", bad_id)]

    def fetch(entry, per):
        if entry["channel_id"] == bad_id:
            raise RuntimeError("yt-dlp exploded")
        return [_video(f"vid0000000{i}", keep_id, views=i) for i in range(5)]

    summary = backfill_thumbnails(
        limit=3, fetch=fetch, entries=entries, known_ids=set(),
        channel_context=lambda cid: [],
        index_fn=lambda videos: {"indexed_now": len(videos), "deferred_for_time": []},
    )
    assert summary["fetch_errors"] == 1
    assert summary["kept"] == 5
    assert summary["indexed_now"] == 3
    assert summary["deferred_by_limit"] == 2


def _write_registry(path, rows):
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["tier", "channel_name", "handle", "channel_id", "category"])
        writer.writerows(rows)


def _search_entry(channel_id, name, subs=None, handle=None, title="A great video title here"):
    return {"channel_id": channel_id, "channel": name, "uploader_id": handle,
            "channel_follower_count": subs, "title": title}


def test_discover_dedupe_threshold_and_append(tmp_path):
    path = tmp_path / "channels.csv"
    existing_id = "UC" + "e" * 22
    _write_registry(path, [["tier1", "Existing", "@existing", existing_id, "Education"]])
    results = [
        _search_entry(existing_id, "Existing", subs=5_000_000),          # already registered
        _search_entry("UC" + "f" * 22, "Handle Twin", subs=5_000_000, handle="@existing"),
        _search_entry("UC" + "g" * 22, "Too Small", subs=500),           # below threshold
        _search_entry("UC" + "h" * 22, "Big New", subs=2_000_000, handle="@bignew"),
        _search_entry("UC" + "i" * 22, "Unknown Subs", subs=None),
        _search_entry("not-a-channel-id", "Bogus", subs=9_000_000),      # invalid ID dropped
    ]
    summary = discover_channels(
        count=500, min_subscribers=100_000,
        search=lambda query, n: results, path=path,
    )
    assert summary["added"] == 2
    assert summary["already_registered"] == 2
    assert summary["below_subscriber_threshold"] == 1
    assert summary["unknown_subscriber_count"] == 1
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    assert len(rows) == 3
    added = rows[1:]
    assert all(row["tier"] == "tier3" for row in added)
    assert {row["channel_name"] for row in added} == {"Big New", "Unknown Subs"}


def test_discover_stops_at_count_and_queries_round_robin(tmp_path):
    path = tmp_path / "channels.csv"
    _write_registry(path, [
        ["tier1", "A", "@a", "UC" + "a" * 22, "Gaming"],
        ["tier1", "B", "@b", "UC" + "b" * 22, "Education"],
    ])
    queries = build_queries(["Gaming", "Education"])
    assert queries[0][0] == "Gaming" and queries[1][0] == "Education"

    counter = {"n": 0}

    def search(query, n):
        counter["n"] += 1
        return [
            _search_entry("UC" + chr(ord("c") + counter["n"]) * 22, f"Chan {counter['n']}", subs=200_000)
        ]

    summary = discover_channels(count=2, min_subscribers=100_000, search=search, path=path)
    assert summary["added"] == 2
    assert summary["queries_run"] == 2  # stopped as soon as the pool filled
