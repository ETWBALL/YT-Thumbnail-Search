import pytest

from thumbnail_search.channels import empty_registry
from thumbnail_search.rss import update_from_rss
from thumbnail_search.store import StorageConfigError


def test_daily_update_reports_storage_error(monkeypatch):
    monkeypatch.setattr("thumbnail_search.rss.resolve_favorites", lambda: {"channel_ids": []})
    monkeypatch.setattr("thumbnail_search.rss.resolve_channels", empty_registry)
    monkeypatch.setattr("thumbnail_search.rss.load_tracked_channels", lambda: [])
    monkeypatch.setattr(
        "thumbnail_search.rss.existing_video_ids",
        lambda: (_ for _ in ()).throw(StorageConfigError("Could not open the LanceDB index in R2.")),
    )
    with pytest.raises(StorageConfigError, match="R2"):
        update_from_rss(channel_ids=[])


def test_daily_update_reports_storage_error_during_maintenance(monkeypatch):
    monkeypatch.setattr("thumbnail_search.rss.resolve_favorites", lambda: {"channel_ids": []})
    monkeypatch.setattr("thumbnail_search.rss.resolve_channels", empty_registry)
    monkeypatch.setattr("thumbnail_search.rss.load_tracked_channels", lambda: [])
    monkeypatch.setattr("thumbnail_search.rss.existing_video_ids", lambda: set())
    monkeypatch.setattr("thumbnail_search.rss.load_pending", lambda: [])
    monkeypatch.setattr("thumbnail_search.rss.save_pending", lambda pending: None)
    monkeypatch.setattr("thumbnail_search.rss.vision_available", lambda: False)
    monkeypatch.setattr(
        "thumbnail_search.rss.table_exists",
        lambda: (_ for _ in ()).throw(StorageConfigError("Could not open the LanceDB index in R2.")),
    )
    with pytest.raises(StorageConfigError, match="R2"):
        update_from_rss(channel_ids=[])


def test_update_rss_limit_defers_overflow_and_caps_captioning(monkeypatch):
    saved_pending: list[list[dict]] = []
    indexed: dict = {}
    caption_limits: list[int | None] = []
    videos = [
        {"video_id": "a", "title": "a", "channel": "fav", "channel_id": "fav", "views": 10, "upload_date": "20240101", "thumbnail_url": "x"},
        {"video_id": "b", "title": "b", "channel": "fav", "channel_id": "fav", "views": 10, "upload_date": "20240101", "thumbnail_url": "x"},
        {"video_id": "c", "title": "c", "channel": "fav", "channel_id": "fav", "views": 10, "upload_date": "20240101", "thumbnail_url": "x"},
    ]

    def fake_index(videos, overwrite=False, deadline=None, caption=True):
        indexed["ids"] = [video["video_id"] for video in videos]
        indexed["caption"] = caption
        return {"indexed_now": 2}

    def fake_caption(force: bool = False, limit: int | None = None):
        caption_limits.append(limit)
        return {"captioned_now": 0, "caption_limit": limit}

    monkeypatch.setattr("thumbnail_search.rss.resolve_favorites", lambda: {"channel_ids": ["fav"]})
    monkeypatch.setattr("thumbnail_search.rss.resolve_channels", empty_registry)
    monkeypatch.setattr("thumbnail_search.rss.existing_video_ids", lambda: set())
    monkeypatch.setattr("thumbnail_search.rss.load_pending", lambda: [])
    monkeypatch.setattr("thumbnail_search.rss.save_pending", lambda pending: saved_pending.append(list(pending)))
    monkeypatch.setattr("thumbnail_search.rss.fetch_channel_feed", lambda channel_id: videos)
    monkeypatch.setattr("thumbnail_search.rss.fetch_channel_videos", lambda channel_id: [])
    monkeypatch.setattr("thumbnail_search.rss.index_videos", fake_index)
    monkeypatch.setattr("thumbnail_search.rss.vision_available", lambda: True)
    monkeypatch.setattr("thumbnail_search.rss.caption_indexed_thumbnails", fake_caption)
    monkeypatch.setattr("thumbnail_search.rss.thin_curiosity_report", lambda *args, **kwargs: {})
    monkeypatch.setattr("thumbnail_search.rss.table_exists", lambda: False)
    monkeypatch.setattr("thumbnail_search.rss.stats", lambda: {"videos": 2})
    monkeypatch.setattr("thumbnail_search.rss.count_unfinished_captions", lambda video_ids=None: 0)

    summary = update_from_rss(channel_ids=["fav"], limit=2)

    assert indexed["ids"] == ["a", "b"]
    assert summary["deferred_by_limit"] == 1
    assert summary["run_limit"] == 2
    assert saved_pending[-1][0]["video_id"] == "c"
    assert caption_limits == []
    assert summary["captioning"]["caption_limit_reached"] is True


def test_update_rss_limit_captions_with_leftover_budget(monkeypatch):
    caption_limits: list[int | None] = []
    videos = [
        {"video_id": "a", "title": "a", "channel": "fav", "channel_id": "fav", "views": 10, "upload_date": "20240101", "thumbnail_url": "x"},
    ]

    monkeypatch.setattr("thumbnail_search.rss.resolve_favorites", lambda: {"channel_ids": ["fav"]})
    monkeypatch.setattr("thumbnail_search.rss.resolve_channels", empty_registry)
    monkeypatch.setattr("thumbnail_search.rss.existing_video_ids", lambda: set())
    monkeypatch.setattr("thumbnail_search.rss.load_pending", lambda: [])
    monkeypatch.setattr("thumbnail_search.rss.save_pending", lambda pending: None)
    monkeypatch.setattr("thumbnail_search.rss.fetch_channel_feed", lambda channel_id: videos)
    monkeypatch.setattr("thumbnail_search.rss.fetch_channel_videos", lambda channel_id: [])
    monkeypatch.setattr(
        "thumbnail_search.rss.index_videos",
        lambda videos, overwrite=False, deadline=None, caption=True: {"indexed_now": 1},
    )
    monkeypatch.setattr("thumbnail_search.rss.vision_available", lambda: True)
    monkeypatch.setattr(
        "thumbnail_search.rss.caption_indexed_thumbnails",
        lambda force=False, limit=None: caption_limits.append(limit) or {"captioned_now": 1, "caption_limit": limit},
    )
    monkeypatch.setattr("thumbnail_search.rss.thin_curiosity_report", lambda *args, **kwargs: {})
    monkeypatch.setattr("thumbnail_search.rss.table_exists", lambda: False)
    monkeypatch.setattr("thumbnail_search.rss.stats", lambda: {"videos": 1})
    monkeypatch.setattr("thumbnail_search.rss.count_unfinished_captions", lambda video_ids=None: 0)

    summary = update_from_rss(channel_ids=["fav"], limit=5)

    assert caption_limits == [4]
    assert summary["captioning"]["caption_limit"] == 4
    assert summary["deferred_by_limit"] == 0
