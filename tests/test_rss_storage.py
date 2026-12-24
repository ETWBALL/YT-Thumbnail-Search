import pytest

from thumbnail_search.rss import update_from_rss
from thumbnail_search.store import StorageConfigError


def test_daily_update_reports_storage_error(monkeypatch):
    monkeypatch.setattr("thumbnail_search.rss.resolve_favorites", lambda: {"channel_ids": []})
    monkeypatch.setattr("thumbnail_search.rss.load_tracked_channels", lambda: [])
    monkeypatch.setattr(
        "thumbnail_search.rss.existing_video_ids",
        lambda: (_ for _ in ()).throw(StorageConfigError("Could not open the LanceDB index in R2.")),
    )
    with pytest.raises(StorageConfigError, match="R2"):
        update_from_rss(channel_ids=[])


def test_daily_update_reports_storage_error_during_maintenance(monkeypatch):
    monkeypatch.setattr("thumbnail_search.rss.resolve_favorites", lambda: {"channel_ids": []})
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
