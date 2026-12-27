from pathlib import Path

import numpy as np
import pytest

from thumbnail_search import config
from thumbnail_search.pipeline import caption_indexed_thumbnails
from thumbnail_search.store import fetch_videos, reset_connection, write_records


def _embedding(seed: int) -> list[float]:
    rng = np.random.default_rng(seed)
    vector = rng.normal(size=config.EMBED_DIM).astype(np.float32)
    vector /= np.linalg.norm(vector)
    return vector.tolist()


def _record(video_id: str, seed: int) -> dict:
    return {
        "video_id": video_id,
        "title": video_id,
        "channel": "channel",
        "channel_id": "UC123",
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "views": 10,
        "upload_date": "20240101",
        "duration": 10,
        "language": "en",
        "category": "1",
        "subscriber_count": 10,
        "ocr_text": "",
        "caption": "",
        "labels": [],
        "curiosity_types": [],
        "scroll_stoppers": [],
        "outlier_score": 1.0,
        "source": "test",
        "embedding": _embedding(seed),
    }


@pytest.fixture
def caption_store(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    thumb_dir = data_dir / "thumbnails"
    thumb_dir.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", data_dir / "lancedb")
    monkeypatch.setattr(config, "THUMBNAIL_DIR", thumb_dir)
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "")
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 100000)
    monkeypatch.setattr(config, "CAPTION_BATCH_SIZE", 4)
    monkeypatch.setattr("thumbnail_search.pipeline.CAPTION_BATCH_SIZE", 4)
    reset_connection()
    ids = [f"vid{i}" for i in range(1, 7)]
    write_records([_record(video_id, index) for index, video_id in enumerate(ids, start=1)], overwrite=True)
    for video_id in ids:
        (thumb_dir / f"{video_id}.jpg").write_bytes(b"jpeg")
    monkeypatch.setattr(
        "thumbnail_search.caption.vision_status",
        lambda: {"available": True, "provider": "gemini", "model": "gemma-4-26b-a4b-it"},
    )
    monkeypatch.setattr(
        "thumbnail_search.download.thumbnail_path",
        lambda video_id, directory=thumb_dir: thumb_dir / f"{video_id}.jpg",
    )
    yield ids
    reset_connection()


def test_caption_writes_completed_batches(caption_store, monkeypatch):
    writes: list[list[str]] = []
    from thumbnail_search import store

    real_update = store.update_captions

    def tracking_update(updates):
        writes.append([item["video_id"] for item in updates])
        return real_update(updates)

    monkeypatch.setattr("thumbnail_search.store.update_captions", tracking_update)

    def fake_describe(path: Path, video_id: str, force: bool = False):
        return {
            "caption": f"caption {video_id}",
            "labels": ["chart"],
            "curiosity_types": ["story"],
            "scroll_stoppers": ["face"],
        }

    monkeypatch.setattr("thumbnail_search.caption.describe_thumbnail", fake_describe)
    summary = caption_indexed_thumbnails()
    assert summary["captioned_now"] == 6
    assert [len(batch) for batch in writes] == [4, 2]
    assert sorted(video_id for batch in writes for video_id in batch) == caption_store
    stored = fetch_videos(caption_store)
    assert stored["vid1"]["caption"] == "caption vid1"
    assert stored["vid6"]["caption"] == "caption vid6"
    assert stored["vid6"]["curiosity_types"] == ["story"]


def test_interrupted_caption_run_keeps_completed_batches(caption_store, monkeypatch):
    seen = {"count": 0}

    def fake_describe(path: Path, video_id: str, force: bool = False):
        seen["count"] += 1
        if seen["count"] == 6:
            import time

            time.sleep(0.2)
            raise KeyboardInterrupt
        return {
            "caption": f"caption {video_id}",
            "labels": ["chart"],
            "curiosity_types": ["story"],
            "scroll_stoppers": ["face"],
        }

    monkeypatch.setattr("thumbnail_search.caption.describe_thumbnail", fake_describe)
    with pytest.raises(KeyboardInterrupt):
        caption_indexed_thumbnails()

    stored = fetch_videos(caption_store)
    captioned = [video_id for video_id, row in stored.items() if row["caption"]]
    # Parallel workers: the five completed captions are kept, the
    # interrupted one stays empty and can resume next run.
    assert 1 <= len(captioned) < 6


def test_caption_limit_stops_and_can_resume(caption_store, monkeypatch):
    def fake_describe(path: Path, video_id: str, force: bool = False):
        return {
            "caption": f"caption {video_id}",
            "labels": ["chart"],
            "curiosity_types": ["story"],
            "scroll_stoppers": ["face"],
        }

    monkeypatch.setattr("thumbnail_search.caption.describe_thumbnail", fake_describe)
    first = caption_indexed_thumbnails(limit=2)
    assert first["captioned_now"] == 2
    assert first["caption_limit"] == 2
    assert first["caption_limit_reached"] is True
    stored = fetch_videos(caption_store)
    captioned = [video_id for video_id, row in stored.items() if row["caption"]]
    assert len(captioned) == 2

    second = caption_indexed_thumbnails(limit=2)
    assert second["captioned_now"] == 2
    stored = fetch_videos(caption_store)
    captioned = [video_id for video_id, row in stored.items() if row["caption"]]
    missing = [video_id for video_id, row in stored.items() if not row["caption"]]
    assert len(captioned) == 4
    assert len(missing) == 2
    for video_id in captioned:
        assert stored[video_id]["caption"] == f"caption {video_id}"
