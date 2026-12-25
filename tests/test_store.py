from pathlib import Path

import numpy as np
import pytest

from thumbnail_search import config
from thumbnail_search.filters import apply_filters, filter_clause
from thumbnail_search.store import (
    StorageConfigError,
    connect,
    connect_calls,
    cosine_similarity,
    fetch_video,
    fetch_videos,
    finalize_writes,
    open_table,
    refresh_table,
    reset_connection,
    storage_uri,
    vector_search,
    write_records,
)


def _embedding(seed: int) -> list[float]:
    rng = np.random.default_rng(seed)
    vector = rng.normal(size=config.EMBED_DIM).astype(np.float32)
    vector /= np.linalg.norm(vector)
    return vector.tolist()


def _record(video_id: str, seed: int, **overrides):
    row = {
        "video_id": video_id,
        "title": f"title {video_id}",
        "channel": "channel",
        "channel_id": "UC123",
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "views": 100,
        "upload_date": "20240101",
        "duration": 120,
        "language": "en",
        "category": "22",
        "subscriber_count": 1000,
        "ocr_text": "HELLO",
        "caption": "",
        "labels": [],
        "curiosity_types": ["moment"],
        "scroll_stoppers": ["face"],
        "outlier_score": 1.2,
        "source": "test",
        "embedding": _embedding(seed),
    }
    row.update(overrides)
    return row


@pytest.fixture
def local_store(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    lance_dir = data_dir / "lancedb"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", lance_dir)
    monkeypatch.setattr(config, "THUMBNAIL_DIR", data_dir / "thumbnails")
    monkeypatch.setattr(config, "SESSION_DB_PATH", data_dir / "search_sessions.sqlite")
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "")
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 100000)
    reset_connection()
    yield lance_dir
    reset_connection()


def test_local_folder_used_when_r2_setting_absent(local_store):
    assert storage_uri() == str(local_store)
    connect()
    assert local_store.exists()


def test_r2_setting_without_keys_refuses_to_start(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    lance_dir = data_dir / "lancedb"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", lance_dir)
    monkeypatch.setattr(config, "THUMBNAIL_DIR", data_dir / "thumbnails")
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "s3://example-bucket/lancedb")
    monkeypatch.setattr(config, "R2_ACCOUNT_ID", "")
    monkeypatch.setattr(config, "R2_ACCESS_KEY_ID", "")
    monkeypatch.setattr(config, "R2_SECRET_ACCESS_KEY", "")
    reset_connection()
    with pytest.raises(StorageConfigError, match="R2_ACCOUNT_ID"):
        connect()
    assert not lance_dir.exists()
    reset_connection()


def test_connection_is_reused(local_store):
    write_records([_record("vid1", 1)], overwrite=True)
    first = connect_calls()
    open_table()
    open_table()
    fetch_video("vid1")
    assert connect_calls() == first


def test_refresh_sees_rows_added_after_write(local_store):
    write_records([_record("vid1", 1)], overwrite=True)
    write_records([_record("vid2", 2)])
    refresh_table()
    found = fetch_videos(["vid1", "vid2"])
    assert set(found) == {"vid1", "vid2"}


def test_batched_page_fetch_matches_single_lookups(local_store):
    write_records([_record("vid1", 1), _record("vid2", 2), _record("vid3", 3)], overwrite=True)
    ids = ["vid3", "vid1"]
    batched = fetch_videos(ids)
    singles = {video_id: fetch_video(video_id) for video_id in ids}
    assert set(batched) == set(singles)
    for video_id in ids:
        assert batched[video_id]["title"] == singles[video_id]["title"]
        assert batched[video_id]["ocr_text"] == singles[video_id]["ocr_text"]


def test_distance_scores_match_old_cosine_scores(local_store):
    rows = [_record("vid1", 1), _record("vid2", 2), _record("vid3", 3)]
    write_records(rows, overwrite=True)
    query = np.asarray(rows[0]["embedding"], dtype=np.float32)
    hits = vector_search(query, 3, exact=True)
    stored = fetch_videos([hit["video_id"] for hit in hits], include_embedding=True)
    old_ranked = sorted(
        rows,
        key=lambda row: (
            -cosine_similarity(query, row["embedding"]),
            row["video_id"],
        ),
    )
    assert [hit["video_id"] for hit in hits] == [row["video_id"] for row in old_ranked]
    for hit in hits:
        old_score = cosine_similarity(query, stored[hit["video_id"]]["embedding"])
        assert hit["image_score"] == pytest.approx(old_score, abs=1e-5)


def test_search_request_does_not_rewrite_table(local_store, monkeypatch):
    write_records([_record("vid1", 1), _record("vid2", 2)], overwrite=True)
    finalize_writes(compact=False)
    table = open_table()
    version = table.version

    class FakeEmbedder:
        def embed_query(self, query: str):
            return np.asarray(_record("vid1", 1)["embedding"], dtype=np.float32)

    monkeypatch.setattr("thumbnail_search.search.get_embedder", lambda: FakeEmbedder())
    monkeypatch.setattr("thumbnail_search.sessions.SESSION_DB_PATH", config.SESSION_DB_PATH)
    from thumbnail_search.api import _require_index
    from thumbnail_search.search import search_text

    _require_index()
    search_text("black cat", limit=2)
    assert open_table().version == version


def test_query_prefilter_keeps_tag_matching_rules(local_store):
    write_records(
        [
            _record("a", 1, curiosity_types=["moment"], scroll_stoppers=["face", "money"]),
            _record("b", 2, curiosity_types=["story"], scroll_stoppers=["bright_colors"]),
            _record("c", 3, curiosity_types=["transformation"], scroll_stoppers=["face"]),
        ],
        overwrite=True,
    )
    filters = {"curiosity_type": "moment,story", "scroll_stopper": "face"}
    clause = filter_clause(filters)
    assert "array_has_any(curiosity_types" in clause
    assert "array_has_any(scroll_stoppers" in clause
    query = np.asarray(_record("a", 1)["embedding"], dtype=np.float32)
    hits = vector_search(query, 10, exact=True, filters=filters)
    python_filtered = apply_filters(
        [
            {"video_id": "a", "curiosity_types": ["moment"], "scroll_stoppers": ["face", "money"]},
            {"video_id": "b", "curiosity_types": ["story"], "scroll_stoppers": ["bright_colors"]},
            {"video_id": "c", "curiosity_types": ["transformation"], "scroll_stoppers": ["face"]},
        ],
        filters,
    )
    assert [hit["video_id"] for hit in hits] == [row["video_id"] for row in python_filtered]


def test_like_fallback_runs_only_when_fts_finds_few_matches(local_store, monkeypatch):
    write_records(
        [
            _record("vid1", 1, ocr_text="ALPHA", title="alpha one", search_text="alpha one ALPHA"),
            _record("vid2", 2, ocr_text="ALPHA", title="alpha two", search_text="alpha two ALPHA"),
            _record("vid3", 3, ocr_text="ALPHA", title="alpha three", search_text="alpha three ALPHA"),
            _record("vid4", 4, ocr_text="ZZTOP", title="other", search_text="other ZZTOP"),
        ],
        overwrite=True,
    )
    finalize_writes(compact=False)
    calls = []

    def fake_substring(query, limit, filters=None):
        calls.append(query)
        return []

    monkeypatch.setattr(config, "LIKE_FALLBACK_MIN_HITS", 3)
    monkeypatch.setattr("thumbnail_search.store.substring_text_search", fake_substring)
    from thumbnail_search.store import text_search

    text_search("ALPHA", 400)
    assert calls == []
    text_search("no-such-token-xyz", 400)
    assert calls


def test_vector_index_rebuild_skips_when_unchanged(local_store, monkeypatch):
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 256)
    rows = [_record(f"vid{i}", i) for i in range(300)]
    write_records(rows, overwrite=True)
    first = finalize_writes(compact=False)
    version = open_table().version
    second = finalize_writes(compact=False)
    assert first.get("built") is True
    assert second.get("skipped") is True
    assert open_table().version == version


def test_recall_uses_seeded_random_rows(local_store, monkeypatch):
    write_records([_record(f"vid{i}", i) for i in range(8)], overwrite=True)
    from thumbnail_search.store import recall_at_k

    monkeypatch.setattr(
        "thumbnail_search.embed.get_embedder",
        lambda: (_ for _ in ()).throw(RuntimeError("model unavailable")),
    )
    report = recall_at_k(sample_size=4, k=3)
    assert report["seed"] == config.RECALL_SEED
    assert report["stored_row_queries"]["sample_size"] == 4
    assert "random stored rows" in report["stored_row_queries"]["selection"]
    assert report["text_queries"]["status"] == "skipped"
