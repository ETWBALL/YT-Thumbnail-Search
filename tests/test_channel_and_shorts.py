from io import BytesIO

import lancedb
import numpy as np
import pyarrow as pa
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from thumbnail_search import config
from thumbnail_search.filters import apply_channel_sort, apply_filters, filter_clause
from thumbnail_search.shorts import (
    classify_shorts_response,
    fill_is_short_flags,
    parse_is_short_flag,
    shorts_url,
)
from thumbnail_search.store import (
    SCHEMA,
    fetch_video,
    open_table,
    reset_connection,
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
        "channel": "Channel A",
        "channel_id": "UCA",
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "views": 100,
        "upload_date": "20240101",
        "duration": 120,
        "language": "en",
        "category": "22",
        "subscriber_count": 1000,
        "ocr_text": "HELLO",
        "caption": "caption",
        "labels": [],
        "curiosity_types": ["moment"],
        "scroll_stoppers": ["face"],
        "outlier_score": 1.2,
        "source": "test",
        "is_short": False,
        "embedding": _embedding(seed),
    }
    row.update(overrides)
    return row


def _image_bytes() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (320, 180), (20, 80, 160)).save(buffer, format="JPEG")
    return buffer.getvalue()


@pytest.fixture
def local_api(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", data_dir / "lancedb")
    monkeypatch.setattr(config, "THUMBNAIL_DIR", data_dir / "thumbnails")
    monkeypatch.setattr(config, "SESSION_DB_PATH", data_dir / "search_sessions.sqlite")
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "")
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 100000)
    monkeypatch.setattr("thumbnail_search.sessions.SESSION_DB_PATH", data_dir / "search_sessions.sqlite")
    reset_connection()
    write_records(
        [
            _record("old", 1, upload_date="20240101", views=50, outlier_score=1.1, is_short=False),
            _record("mid", 2, upload_date="20240301", views=400, outlier_score=2.4, is_short=True, duration=180),
            _record(
                "new",
                3,
                upload_date="20240601",
                views=900,
                outlier_score=4.0,
                is_short=False,
                channel="Channel A",
            ),
            _record(
                "other",
                4,
                channel="Channel B",
                channel_id="UCB",
                upload_date="20240501",
                views=800,
                outlier_score=3.0,
                is_short=True,
            ),
            _record("unknown", 5, upload_date="20240201", views=200, outlier_score=1.5, is_short=None),
        ],
        overwrite=True,
    )

    class FakeEmbedder:
        def embed_query(self, query: str):
            return np.asarray(_record("new", 3)["embedding"], dtype=np.float32)

        def embed_images(self, paths):
            return np.asarray([_embedding(3)], dtype=np.float32)

    monkeypatch.setattr("thumbnail_search.search.get_embedder", lambda: FakeEmbedder())
    monkeypatch.setattr("thumbnail_search.embed.get_embedder", lambda: FakeEmbedder())
    from thumbnail_search.api import app

    with TestClient(app) as client:
        yield client
    reset_connection()


def test_shorts_url_classification_does_not_use_duration():
    assert shorts_url("abc123xyz01") == "https://www.youtube.com/shorts/abc123xyz01"
    assert classify_shorts_response("shortid1234", 200, None, "https://www.youtube.com/shorts/shortid1234") is True
    assert (
        classify_shorts_response(
            "dQw4w9WgXcQ",
            303,
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        )
        is False
    )
    assert classify_shorts_response("missing", 500, None, "https://www.youtube.com/shorts/missing") is None
    assert parse_is_short_flag(None) is None
    assert parse_is_short_flag("true") is True
    assert parse_is_short_flag("false") is False


def test_channel_sort_defaults_to_newest():
    rows = [
        {"video_id": "b", "upload_date": "20240101", "views": 10, "outlier_score": 9.0},
        {"video_id": "a", "upload_date": "20240601", "views": 50, "outlier_score": 1.0},
        {"video_id": "c", "upload_date": "20240301", "views": 80, "outlier_score": 3.0},
    ]
    assert [row["video_id"] for row in apply_channel_sort(rows, None)] == ["a", "c", "b"]
    assert [row["video_id"] for row in apply_channel_sort(rows, "views")] == ["c", "a", "b"]
    assert [row["video_id"] for row in apply_channel_sort(rows, "outlier")] == ["b", "c", "a"]


def test_is_short_filter_treats_unknown_as_neither():
    rows = [
        {"video_id": "a", "is_short": True},
        {"video_id": "b", "is_short": False},
        {"video_id": "c", "is_short": None},
    ]
    assert [row["video_id"] for row in apply_filters(rows, {"is_short": True})] == ["a"]
    assert [row["video_id"] for row in apply_filters(rows, {"is_short": False})] == ["b"]
    assert [row["video_id"] for row in apply_filters(rows, {})] == ["a", "b", "c"]
    assert "is_short = true" in filter_clause({"is_short": True})
    assert "video_id = '__no_short_flag__'" in filter_clause({"is_short": False}, columns={"video_id"})


def test_channel_view_lists_one_channel_and_pages(local_api):
    client = local_api
    first = client.get("/api/channel?channel_id=UCA&limit=2")
    assert first.status_code == 200
    payload = first.json()
    assert payload["channel"] == "Channel A"
    assert payload.get("channel_handle") is None
    assert set(payload) >= {"search_id", "next_cursor", "results", "channel"}
    assert [row["video_id"] for row in payload["results"]] == ["new", "mid"]
    assert all(row["channel_id"] == "UCA" for row in payload["results"])
    assert all(row["channel_handle"] is None for row in payload["results"])
    assert all("is_short" in row for row in payload["results"])
    assert payload["next_cursor"]

    second = client.get(f"/api/channel?cursor={payload['next_cursor']}&limit=2")
    assert second.status_code == 200
    later = second.json()
    assert later["search_id"] == payload["search_id"]
    assert later["channel"] == "Channel A"
    assert [row["video_id"] for row in later["results"]] == ["unknown", "old"]
    assert later["next_cursor"] is None

    views = client.get("/api/channel?channel_id=UCA&sort=views&limit=4")
    assert [row["video_id"] for row in views.json()["results"]] == ["new", "mid", "unknown", "old"]
    outlier = client.get("/api/channel?channel_id=UCA&sort=outlier&limit=4")
    assert [row["video_id"] for row in outlier.json()["results"]] == ["new", "mid", "unknown", "old"]
    shorts = client.get("/api/channel?channel_id=UCA&is_short=true&limit=4")
    assert [row["video_id"] for row in shorts.json()["results"]] == ["mid"]
    missing = client.get("/api/channel?channel_id=NOPE")
    assert missing.status_code == 404


def test_channel_cursor_expires(local_api, monkeypatch):
    client = local_api
    from thumbnail_search.sessions import SearchExpired

    def boom(search_id):
        raise SearchExpired(search_id)

    monkeypatch.setattr("thumbnail_search.search.load_search", boom)
    response = client.get("/api/channel?cursor=expired:0")
    assert response.status_code == 410


def test_search_similar_and_image_include_channel_id_and_is_short(local_api):
    client = local_api
    search = client.get("/api/search?q=hello&limit=5")
    assert search.status_code == 200
    assert search.json()["results"]
    for row in search.json()["results"]:
        assert row["channel_id"]
        assert "is_short" in row

    similar = client.get("/api/similar?video_id=new&limit=5")
    assert similar.status_code == 200
    for row in similar.json()["results"]:
        assert row["channel_id"]
        assert "is_short" in row

    image = client.post(
        "/api/search-image",
        files={"image": ("thumb.jpg", _image_bytes(), "image/jpeg")},
        data={"limit": "5"},
    )
    assert image.status_code == 200
    for row in image.json()["results"]:
        assert row["channel_id"]
        assert "is_short" in row


def test_search_and_similar_is_short_filter(local_api):
    client = local_api
    shorts = client.get("/api/search?q=hello&limit=8&is_short=true")
    assert shorts.status_code == 200
    assert shorts.json()["results"]
    assert all(row["is_short"] is True for row in shorts.json()["results"])

    longs = client.get("/api/similar?video_id=new&limit=8&is_short=false")
    assert longs.status_code == 200
    assert all(row["is_short"] is False for row in longs.json()["results"])

    image = client.post(
        "/api/search-image?is_short=true",
        files={"image": ("thumb.jpg", _image_bytes(), "image/jpeg")},
        data={"limit": "8"},
    )
    assert image.status_code == 200
    assert all(row["is_short"] is True for row in image.json()["results"])


def test_post_search_and_similar_respect_filters(local_api):
    client = local_api
    posted = client.post(
        "/api/search",
        json={"q": "hello", "limit": 8, "min_views": 800, "is_short": False},
    )
    assert posted.status_code == 200
    ids = [row["video_id"] for row in posted.json()["results"]]
    assert ids
    assert set(ids) <= {"new", "other"}
    assert all(row["views"] >= 800 and row["is_short"] is False for row in posted.json()["results"])

    similar = client.post(
        "/api/similar",
        json={"video_id": "new", "limit": 8, "is_short": True, "curiosity_type": "moment"},
    )
    assert similar.status_code == 200
    assert similar.json()["results"]
    assert all(row["is_short"] is True for row in similar.json()["results"])


def test_missing_is_short_column_is_unknown_and_search_does_not_rewrite(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    lance_dir = data_dir / "lancedb"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", lance_dir)
    monkeypatch.setattr(config, "THUMBNAIL_DIR", data_dir / "thumbnails")
    monkeypatch.setattr(config, "SESSION_DB_PATH", data_dir / "search_sessions.sqlite")
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "")
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 100000)
    monkeypatch.setattr("thumbnail_search.sessions.SESSION_DB_PATH", data_dir / "search_sessions.sqlite")
    reset_connection()

    old_schema = pa.schema([field for field in SCHEMA if field.name != "is_short"])
    record = _record("legacy", 1)
    record.pop("is_short")
    arrays = []
    for field in old_schema:
        arrays.append(pa.array([record.get(field.name)], type=field.type))
    db = lancedb.connect(str(lance_dir))
    db.create_table("thumbnails", data=pa.Table.from_arrays(arrays, schema=old_schema))
    reset_connection()

    class FakeEmbedder:
        def embed_query(self, query: str):
            return np.asarray(record["embedding"], dtype=np.float32)

    monkeypatch.setattr("thumbnail_search.search.get_embedder", lambda: FakeEmbedder())
    from thumbnail_search.api import app

    table = open_table()
    version = table.version
    names = {field.name for field in table.schema}
    assert "is_short" not in names

    with TestClient(app) as client:
        search = client.get("/api/search?q=hello&limit=2")
        assert search.status_code == 200
        assert search.json()["results"][0]["is_short"] is None
        assert search.json()["results"][0]["channel_id"] == "UCA"
        filtered = client.get("/api/search?q=hello&limit=2&is_short=true")
        assert filtered.status_code == 200
        assert filtered.json()["results"] == []
        channel = client.get("/api/channel?channel_id=UCA&limit=2")
        assert channel.status_code == 200
        assert channel.json()["results"][0]["is_short"] is None

    after = open_table()
    assert after.version == version
    assert "is_short" not in {field.name for field in after.schema}
    stored = fetch_video("legacy")
    assert stored["caption"] == "caption"
    reset_connection()


def test_adding_is_short_column_keeps_existing_rows(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    lance_dir = data_dir / "lancedb"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", lance_dir)
    monkeypatch.setattr(config, "THUMBNAIL_DIR", data_dir / "thumbnails")
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "")
    reset_connection()

    old_schema = pa.schema([field for field in SCHEMA if field.name != "is_short"])
    record = _record("legacy", 1, caption="keep me")
    record.pop("is_short")
    arrays = [pa.array([record.get(field.name)], type=field.type) for field in old_schema]
    db = lancedb.connect(str(lance_dir))
    db.create_table("thumbnails", data=pa.Table.from_arrays(arrays, schema=old_schema))
    reset_connection()

    from thumbnail_search.store import ensure_is_short_column

    added = ensure_is_short_column()
    assert added is True
    stored = fetch_video("legacy")
    assert stored["caption"] == "keep me"
    assert stored["is_short"] is None
    assert open_table().count_rows() == 1
    reset_connection()


def test_backfill_fills_flag_without_rebuilding_index(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", data_dir / "lancedb")
    monkeypatch.setattr(config, "THUMBNAIL_DIR", data_dir / "thumbnails")
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "")
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 100000)
    reset_connection()
    write_records(
        [
            _record("short", 1, is_short=None, duration=180),
            _record("long", 2, is_short=None, duration=20),
        ],
        overwrite=True,
    )
    before = open_table()
    indices_before = [str(item) for item in before.list_indices()]

    def fake_resolve(video_id: str):
        return video_id == "short"

    monkeypatch.setattr("thumbnail_search.shorts.resolve_is_short", fake_resolve)
    from thumbnail_search.shorts import backfill_is_short

    summary = backfill_is_short(resolver=fake_resolve, workers=2, batch_size=1)
    assert summary["checked"] == 2
    assert summary["labeled_shorts"] == 1
    assert summary["labeled_long_form"] == 1
    assert summary["already_labeled"] == 0
    assert summary["still_unknown"] == 0
    assert summary["updated"] == 2
    assert summary["rebuilt_index"] is False
    assert fetch_video("short")["is_short"] is True
    assert fetch_video("long")["is_short"] is False
    assert fetch_video("short")["caption"] == "caption"
    assert fetch_video("long")["duration"] == 20
    after = open_table()
    assert [str(item) for item in after.list_indices()] == indices_before
    reset_connection()


def test_backfill_skips_known_flags_unless_forced(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", data_dir / "lancedb")
    monkeypatch.setattr(config, "THUMBNAIL_DIR", data_dir / "thumbnails")
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "")
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 100000)
    reset_connection()
    write_records(
        [
            _record("known-short", 1, is_short=True, duration=20),
            _record("known-long", 2, is_short=False, duration=180),
            _record("unknown", 3, is_short=None, duration=15),
        ],
        overwrite=True,
    )
    calls = []

    def fake_resolve(video_id: str):
        calls.append(video_id)
        return video_id != "known-long"

    from thumbnail_search.shorts import backfill_is_short, format_shorts_summary

    summary = backfill_is_short(resolver=fake_resolve, workers=1, batch_size=10)
    assert calls == ["unknown"]
    assert summary["checked"] == 1
    assert summary["labeled_shorts"] == 1
    assert summary["already_labeled"] == 2
    assert summary["still_unknown"] == 0
    assert fetch_video("known-short")["is_short"] is True
    assert fetch_video("known-long")["is_short"] is False
    assert "Already labeled: 2" in format_shorts_summary(summary)

    def force_resolve(video_id: str):
        calls.append(video_id)
        return True

    forced = backfill_is_short(force=True, resolver=force_resolve, workers=1, batch_size=10)
    assert set(calls) == {"unknown", "known-short", "known-long"}
    assert forced["checked"] == 3
    assert forced["already_labeled"] == 0
    assert forced["labeled_shorts"] == 1
    assert fetch_video("known-long")["is_short"] is True
    reset_connection()


def test_backfill_keeps_saved_labels_when_a_later_check_fails(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", data_dir / "lancedb")
    monkeypatch.setattr(config, "THUMBNAIL_DIR", data_dir / "thumbnails")
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "")
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 100000)
    reset_connection()
    write_records(
        [
            _record("first", 1, is_short=None),
            _record("second", 2, is_short=None),
        ],
        overwrite=True,
    )

    seen = []

    def fake_resolve(video_id: str):
        seen.append(video_id)
        if len(seen) > 1:
            raise RuntimeError("interrupted")
        return True

    from thumbnail_search.shorts import backfill_is_short

    try:
        backfill_is_short(resolver=fake_resolve, workers=1, batch_size=1)
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected the second check to fail")
    assert len(seen) == 2
    assert fetch_video(seen[0])["is_short"] is True
    assert fetch_video(seen[1])["is_short"] is None
    reset_connection()


def test_label_shorts_workflow_is_manual_and_shares_the_writer_lock():
    from pathlib import Path

    text = Path(".github/workflows/thumbnail-search-label-shorts.yml").read_text()
    assert "workflow_dispatch:" in text
    assert "\nschedule:" not in text
    assert "group: thumbnail-r2-index-writer" in text
    assert "cancel-in-progress: false" in text
    assert "python -m thumbnail_search backfill-shorts" in text
    assert "GEMINI_API_KEY" not in text
    assert "caption" not in text


def test_rss_index_path_fills_is_short_for_new_uploads(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", data_dir / "lancedb")
    monkeypatch.setattr(config, "THUMBNAIL_DIR", data_dir / "thumbnails")
    monkeypatch.setattr(config, "CHANNELS_PATH", data_dir / "tracked_channels.json")
    monkeypatch.setattr(config, "MANIFEST_PATH", data_dir / "index_manifest.json")
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "")
    monkeypatch.setattr(config, "KEEP_THUMBNAILS", True)
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 100000)
    reset_connection()
    write_records([_record("existing", 1, is_short=False)], overwrite=True)

    thumb = data_dir / "thumbnails" / "fresh.jpg"
    thumb.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (320, 180), (10, 20, 30)).save(thumb, format="JPEG")

    monkeypatch.setattr("thumbnail_search.pipeline.CHANNELS_PATH", data_dir / "tracked_channels.json")
    monkeypatch.setattr("thumbnail_search.pipeline.MANIFEST_PATH", data_dir / "index_manifest.json")
    monkeypatch.setattr(
        "thumbnail_search.pipeline.download_thumbnails",
        lambda video_ids: {"fresh": thumb},
    )

    class FakeEmbedder:
        def embed_images(self, paths):
            return np.asarray([_embedding(9)], dtype=np.float32)

    class FakeOCR:
        def read(self, path):
            return ""

    monkeypatch.setattr("thumbnail_search.pipeline.get_embedder", lambda: FakeEmbedder())
    monkeypatch.setattr("thumbnail_search.pipeline.get_ocr", lambda: FakeOCR())
    monkeypatch.setattr("thumbnail_search.pipeline.vision_status", lambda: {"available": False})
    monkeypatch.setattr(
        "thumbnail_search.shorts.resolve_is_short",
        lambda video_id: video_id == "fresh",
    )

    from thumbnail_search.pipeline import index_videos

    summary = index_videos(
        [
            {
                "video_id": "fresh",
                "title": "fresh upload",
                "channel": "Channel A",
                "channel_id": "UCA",
                "views": 12,
                "upload_date": "20241201",
                "duration": None,
                "language": None,
                "category": None,
                "subscriber_count": None,
                "thumbnail_url": "https://i.ytimg.com/vi/fresh/hqdefault.jpg",
                "source": "rss",
            }
        ],
        overwrite=False,
    )
    assert summary["indexed_now"] == 1
    stored = fetch_video("fresh")
    assert stored["is_short"] is True
    assert stored["duration"] is None
    reset_connection()


def test_fill_is_short_flags_uses_resolver_not_duration():
    videos = [
        {"video_id": "short", "duration": 180},
        {"video_id": "long", "duration": 20},
        {"video_id": "rss", "duration": None},
    ]
    fill_is_short_flags(videos, resolver=lambda video_id: video_id != "long")
    assert [video["is_short"] for video in videos] == [True, False, True]
