"""Backend speed/scale guards: fewer R2 round trips, caching, slim reads."""

from __future__ import annotations

import numpy as np
import pytest

from thumbnail_search import config


def _row(video_id: str, **overrides):
    row = {
        "video_id": video_id,
        "title": f"title {video_id}",
        "channel": "channel",
        "channel_id": "UC123",
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "views": 100,
        "ocr_text": "HELLO",
        "score": 0.5,
        "outlier_score": 1.2,
        "match": "visual",
        "match_reasons": ["image"],
        "matched_terms": [],
        "caption": "",
        "labels": [],
        "curiosity_types": [],
        "scroll_stoppers": [],
        "rerank_score": None,
        "image_score": 0.5,
        "text_score": 0.0,
        "match_source": "image",
        "upload_date": "20240101",
        "duration": 120,
        "language": "en",
        "category": "22",
        "subscriber_count": 1000,
        "exact_text_match": False,
        "is_short": False,
    }
    row.update(overrides)
    return row


def test_candidate_pools_are_sized_for_scale_not_the_whole_index():
    # 192+192 candidates for a 36-row page; saved list stays bounded so
    # ranking/session work does not grow with the table toward ~2M rows.
    assert config.VECTOR_CANDIDATES <= 256
    assert config.TEXT_CANDIDATES <= 256
    assert config.SAVED_RESULT_LIMIT <= 512


def test_first_page_does_not_refetch_from_store(monkeypatch):
    from thumbnail_search import search

    search.clear_search_caches()
    ranked = [_row(f"vid{i}") for i in range(50)]
    calls = {"rank": 0}

    def fake_rank(query, **kwargs):
        calls["rank"] += 1
        return [dict(row) for row in ranked], None

    monkeypatch.setattr(search, "rank_text_query", fake_rank)
    monkeypatch.setattr(search, "save_search", lambda payload: "search123")
    monkeypatch.setattr(search, "table_version", lambda: 7)

    def forbidden_fetch(*args, **kwargs):
        raise AssertionError("first page must not refetch rows from LanceDB")

    monkeypatch.setattr(search, "fetch_videos", forbidden_fetch)

    payload = search.search_text("black cat", limit=36)
    assert payload["count"] == 36
    assert payload["total"] == 50
    assert payload["next_cursor"] == "search123:36"
    assert payload["timings_ms"] is not None

    # Repeat search hits the cache instead of re-ranking.
    again = search.search_text("black cat", limit=36)
    assert calls["rank"] == 1
    assert again["timings_ms"].get("cache_hit") == 1.0
    search.clear_search_caches()


def test_index_readiness_is_cached(monkeypatch):
    from thumbnail_search import api

    calls = {"exists": 0, "schema": 0}

    def fake_exists():
        calls["exists"] += 1
        return True

    def fake_schema():
        calls["schema"] += 1
        return True

    monkeypatch.setattr(api, "table_exists", fake_exists)
    monkeypatch.setattr(api, "schema_ready", fake_schema)
    api._READY_CACHE.update({"checked_at": 0.0, "ready": False, "schema": False, "error": None})

    api._require_index()
    api._require_index()
    api._require_index()
    assert calls == {"exists": 1, "schema": 1}


def test_health_does_not_scan_stats(monkeypatch):
    from thumbnail_search import api

    monkeypatch.setattr(api, "_index_status", lambda force=False: {"ready": True, "schema": True, "error": None})
    monkeypatch.setattr(api, "cached_stats", lambda: {"thumbnails": 3000, "channels": 42})

    def forbidden_stats():
        raise AssertionError("health must not run a full stats scan")

    monkeypatch.setattr(api, "stats", forbidden_stats)
    payload = api.health()
    assert payload["ok"] is True
    assert payload["index"]["thumbnails"] == 3000
    assert payload["stats_pending"] is False


def test_gzip_middleware_installed():
    from fastapi.middleware.gzip import GZipMiddleware

    from thumbnail_search.api import app

    assert any(middleware.cls is GZipMiddleware for middleware in app.user_middleware)


def test_fill_image_scores_vectorized(monkeypatch):
    from thumbnail_search import search

    query = np.asarray([1.0, 0.0], dtype=np.float32)
    image_hits = [_row("a", image_score=0.9)]
    text_hits = [_row("a"), _row("b"), _row("c")]
    monkeypatch.setattr(
        search,
        "fetch_embeddings",
        lambda ids: {"b": [1.0, 0.0], "c": [0.0, 1.0]},
    )
    search._fill_image_scores(query, image_hits, text_hits)
    assert text_hits[0]["image_score"] == pytest.approx(0.9)
    assert text_hits[1]["image_score"] == pytest.approx(1.0)
    assert text_hits[2]["image_score"] == pytest.approx(0.0)


def test_candidate_columns_exclude_duplicate_text():
    from thumbnail_search.store import CANDIDATE_COLUMNS, PUBLIC_COLUMNS

    for columns in (CANDIDATE_COLUMNS, PUBLIC_COLUMNS):
        assert "search_text" not in columns
        assert "labels_text" not in columns
        assert "source" not in columns
