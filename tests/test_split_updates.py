from pathlib import Path

import numpy as np
import pytest

from thumbnail_search import config
from thumbnail_search.pipeline import (
    caption_indexed_thumbnails,
    caption_previous_thumbnails,
    caption_uncaptioned_thumbnails,
    row_needs_caption,
)
from thumbnail_search.channels import empty_registry
from thumbnail_search.rss import add_new_thumbnails, update_from_rss
from thumbnail_search.store import fetch_videos, reset_connection, update_captions, write_records


WORKFLOW_DIR = Path(__file__).resolve().parents[1] / ".github" / "workflows"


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


def _favorite_videos():
    return [
        {
            "video_id": "a",
            "title": "a",
            "channel": "fav",
            "channel_id": "fav",
            "views": 10,
            "upload_date": "20240101",
            "thumbnail_url": "x",
        },
        {
            "video_id": "b",
            "title": "b",
            "channel": "fav",
            "channel_id": "fav",
            "views": 10,
            "upload_date": "20240101",
            "thumbnail_url": "x",
        },
        {
            "video_id": "c",
            "title": "c",
            "channel": "fav",
            "channel_id": "fav",
            "views": 10,
            "upload_date": "20240101",
            "thumbnail_url": "x",
        },
    ]


def _patch_add_run(monkeypatch, known, caption_calls, indexed, videos=None):
    videos = videos or _favorite_videos()

    def fake_index(batch, overwrite=False, deadline=None, caption=True):
        ids = [video["video_id"] for video in batch if video["video_id"] not in known]
        known.update(ids)
        indexed["ids"] = ids
        indexed["caption"] = caption
        return {"indexed_now": len(ids)}

    def fake_caption(force: bool = False, limit: int | None = None, video_ids=None, deadline=None):
        caption_calls.append(
            {
                "limit": limit,
                "video_ids": None if video_ids is None else set(video_ids),
            }
        )
        return {"captioned_now": 0 if video_ids is None else len(set(video_ids)), "caption_limit": limit}

    monkeypatch.setattr("thumbnail_search.rss.resolve_favorites", lambda: {"channel_ids": ["fav"]})
    monkeypatch.setattr("thumbnail_search.rss.resolve_channels", empty_registry)
    monkeypatch.setattr("thumbnail_search.rss.existing_video_ids", lambda: set(known))
    monkeypatch.setattr("thumbnail_search.rss.load_pending", lambda: [])
    monkeypatch.setattr("thumbnail_search.rss.save_pending", lambda pending: None)
    monkeypatch.setattr("thumbnail_search.rss.fetch_channel_feed", lambda channel_id: videos)
    monkeypatch.setattr("thumbnail_search.rss.fetch_channel_videos", lambda channel_id: [])
    monkeypatch.setattr("thumbnail_search.rss.index_videos", fake_index)
    monkeypatch.setattr("thumbnail_search.rss.vision_available", lambda: True)
    monkeypatch.setattr("thumbnail_search.rss.caption_indexed_thumbnails", fake_caption)
    monkeypatch.setattr("thumbnail_search.rss.thin_curiosity_report", lambda *args, **kwargs: {})
    monkeypatch.setattr("thumbnail_search.rss.table_exists", lambda: False)
    monkeypatch.setattr("thumbnail_search.rss.stats", lambda: {"videos": len(known), "thumbnails": len(known)})
    monkeypatch.setattr(
        "thumbnail_search.rss.count_unfinished_captions",
        lambda video_ids=None: len(set(video_ids or [])) if video_ids is not None else 4,
    )


def test_add_thumbnails_indexes_new_uploads_without_captioning(monkeypatch):
    known = {"old1", "old2"}
    caption_calls: list[dict] = []
    indexed: dict = {}
    _patch_add_run(monkeypatch, known, caption_calls, indexed)

    summary = add_new_thumbnails(channel_ids=["fav"], limit=2)

    assert indexed["ids"] == ["a", "b"]
    assert indexed["caption"] is False
    assert caption_calls == []
    assert summary["action"] == "add-new"
    assert summary["added"] == 2
    assert summary["captioned"] == 0
    assert summary["remaining"] == 1
    assert summary["deferred_by_limit"] == 1
    assert summary["caption_new_only"] is True
    assert summary["captioning"] is None
    assert summary["result_summary"] == "Add new thumbnails: added 2, remaining 1 new uploads"


def test_add_thumbnails_does_not_caption_after_indexing(monkeypatch):
    known = {"old1"}
    caption_calls: list[dict] = []
    indexed: dict = {}
    _patch_add_run(monkeypatch, known, caption_calls, indexed, videos=_favorite_videos()[:1])

    summary = add_new_thumbnails(channel_ids=["fav"], limit=5)

    assert indexed["ids"] == ["a"]
    assert indexed["caption"] is False
    assert caption_calls == []
    assert summary["added"] == 1
    assert summary["captioned"] == 0
    assert summary["remaining"] == 0
    assert summary["result_summary"] == "Add new thumbnails: added 1, remaining 0 new uploads"


def test_add_thumbnails_cli_writes_markdown_job_summary(tmp_path, monkeypatch):
    out = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(out))
    monkeypatch.setattr("thumbnail_search.store.validate_storage_config", lambda: None)
    monkeypatch.setattr(
        "thumbnail_search.rss.add_new_thumbnails",
        lambda limit: {
            "action": "add-new",
            "added": 123,
            "remaining": 45,
            "result_summary": "Add new thumbnails: added 123, remaining 45 new uploads",
        },
    )
    from thumbnail_search.__main__ import main

    assert main(["add-thumbnails", "--limit", "5000"]) == 0

    text = out.read_text()
    assert "## Add new thumbnails" in text
    assert "Add new thumbnails: added 123, remaining 45 new uploads" in text
    assert "- **added**: 123" in text
    assert "- **remaining**: 45" in text


def test_add_thumbnails_default_limit_is_5000():
    from thumbnail_search.config import ADD_THUMBNAILS_LIMIT

    assert ADD_THUMBNAILS_LIMIT == 5000


def test_index_videos_caption_false_leaves_rows_uncaptioned(caption_store, monkeypatch):
    describe_calls: list[str] = []
    data_dir = config.DATA_DIR
    thumb_dir = config.THUMBNAIL_DIR
    fresh = thumb_dir / "fresh.jpg"
    fresh.write_bytes(b"jpeg")

    monkeypatch.setattr("thumbnail_search.pipeline.CHANNELS_PATH", data_dir / "tracked_channels.json")
    monkeypatch.setattr("thumbnail_search.pipeline.MANIFEST_PATH", data_dir / "index_manifest.json")
    monkeypatch.setattr(
        "thumbnail_search.pipeline.download_thumbnails",
        lambda video_ids: {"fresh": fresh},
    )

    class FakeEmbedder:
        def embed_images(self, paths):
            return np.asarray([_embedding(99)], dtype=np.float32)

    class FakeOCR:
        def read(self, path):
            return ""

    def fake_describe(path, video_id: str, force: bool = False):
        describe_calls.append(video_id)
        return {
            "caption": "should not be written",
            "labels": ["chart"],
            "curiosity_types": ["story"],
            "scroll_stoppers": ["face"],
        }

    monkeypatch.setattr("thumbnail_search.pipeline.get_embedder", lambda: FakeEmbedder())
    monkeypatch.setattr("thumbnail_search.pipeline.get_ocr", lambda: FakeOCR())
    monkeypatch.setattr(
        "thumbnail_search.pipeline.vision_status",
        lambda: {"available": True, "provider": "gemini", "model": "gemma-4-26b-a4b-it"},
    )
    monkeypatch.setattr("thumbnail_search.pipeline.describe_thumbnail", fake_describe)
    monkeypatch.setattr("thumbnail_search.pipeline.fill_is_short_flags", lambda videos: None)
    monkeypatch.setattr("thumbnail_search.pipeline.compute_outlier_scores", lambda videos: {"fresh": 1.0})
    monkeypatch.setattr("thumbnail_search.pipeline.KEEP_THUMBNAILS", True)
    monkeypatch.setattr("thumbnail_search.pipeline.finalize_writes", lambda compact=False: None)

    from thumbnail_search.pipeline import index_videos

    summary = index_videos(
        [
            {
                "video_id": "fresh",
                "title": "fresh",
                "channel": "channel",
                "channel_id": "UC123",
                "views": 10,
                "upload_date": "20240101",
                "duration": None,
                "language": "en",
                "category": "1",
                "subscriber_count": 10,
                "thumbnail_url": "https://i.ytimg.com/vi/fresh/hqdefault.jpg",
                "source": "rss",
            }
        ],
        overwrite=False,
        caption=False,
    )
    stored = fetch_videos(["fresh"])["fresh"]

    assert summary["indexed_now"] == 1
    assert describe_calls == []
    assert stored["caption"] == ""
    assert stored["labels"] == []
    assert stored["curiosity_types"] == []
    assert stored["scroll_stoppers"] == []


def test_update_rss_still_captions_old_backlog_with_leftover_budget(monkeypatch):
    known = set()
    caption_calls: list[dict] = []
    indexed: dict = {}
    _patch_add_run(monkeypatch, known, caption_calls, indexed, videos=_favorite_videos()[:1])

    summary = update_from_rss(channel_ids=["fav"], limit=5)

    assert indexed["caption"] is True
    assert caption_calls == [{"limit": 4, "video_ids": None}]
    assert summary["caption_new_only"] is False


def test_row_needs_caption_requires_a_caption_and_either_tag_list():
    assert row_needs_caption({"caption": "", "curiosity_types": [], "scroll_stoppers": []}) is True
    assert row_needs_caption({"caption": "text", "curiosity_types": [], "scroll_stoppers": []}) is True
    assert row_needs_caption({"caption": "text", "curiosity_types": None, "scroll_stoppers": None}) is True
    assert row_needs_caption({"caption": "", "curiosity_types": ["story"], "scroll_stoppers": []}) is True
    assert row_needs_caption({"caption": "text", "curiosity_types": ["story"], "scroll_stoppers": []}) is False
    assert row_needs_caption({"caption": "text", "curiosity_types": [], "scroll_stoppers": ["face"]}) is False
    assert (
        row_needs_caption({"caption": "text", "curiosity_types": ["story"], "scroll_stoppers": ["face"]}) is False
    )


def _described(video_id: str) -> dict:
    return {
        "caption": f"caption {video_id}",
        "labels": ["chart"],
        "curiosity_types": ["story"],
        "scroll_stoppers": ["face"],
    }


def _seed_mixed_caption_rows() -> None:
    """Leave vid5 empty. The other rows cover the fully-captioned and unfinished cases."""
    update_captions(
        [
            {
                "video_id": "vid1",
                "caption": "caption without tags",
                "labels": [],
                "curiosity_types": [],
                "scroll_stoppers": [],
            },
            {
                "video_id": "vid2",
                "caption": "fully done",
                "labels": ["chart"],
                "curiosity_types": ["story"],
                "scroll_stoppers": ["face"],
            },
            {
                "video_id": "vid3",
                "caption": "curiosity only",
                "labels": [],
                "curiosity_types": ["story"],
                "scroll_stoppers": [],
            },
            {
                "video_id": "vid4",
                "caption": "stopper only",
                "labels": [],
                "curiosity_types": [],
                "scroll_stoppers": ["face"],
            },
            {
                "video_id": "vid6",
                "caption": "",
                "labels": [],
                "curiosity_types": ["story"],
                "scroll_stoppers": [],
            },
        ]
    )


def _track_caption_scan(monkeypatch) -> list[str]:
    scanned: list[str] = []

    def tracking_tqdm(rows, **kwargs):
        # Parallel captioning iterates futures, not rows; scan tracking
        # is asserted through describe calls instead.
        return rows

    monkeypatch.setattr("thumbnail_search.pipeline.tqdm", tracking_tqdm)
    return scanned


def test_caption_previous_does_not_add_thumbnails(monkeypatch):
    indexed = {"called": False}
    rss_called = {"called": False}

    def fail_index(*_args, **_kwargs):
        indexed["called"] = True
        raise AssertionError("caption-previous must not index new thumbnails")

    def fail_rss(*_args, **_kwargs):
        rss_called["called"] = True
        raise AssertionError("caption-previous must not fetch RSS uploads")

    monkeypatch.setattr(
        "thumbnail_search.pipeline.caption_indexed_thumbnails",
        lambda limit=None, deadline=None, **_kwargs: {
            "captioned_now": 3,
            "caption_limit": limit,
            "remaining": 2,
        },
    )
    monkeypatch.setattr("thumbnail_search.pipeline.count_unfinished_captions", lambda video_ids=None: 2)
    monkeypatch.setattr("thumbnail_search.pipeline.stats", lambda: {"thumbnails": 10, "captioned": 8})
    monkeypatch.setattr("thumbnail_search.pipeline.index_videos", fail_index)
    monkeypatch.setattr("thumbnail_search.rss.update_from_rss", fail_rss)
    monkeypatch.setattr("thumbnail_search.store.table_exists", lambda: False)

    summary = caption_previous_thumbnails(limit=5)

    assert indexed["called"] is False
    assert rss_called["called"] is False
    assert summary["action"] == "caption-previous"
    assert summary["added"] == 0
    assert summary["captioned"] == 3
    assert summary["remaining"] == 2
    assert summary["run_limit"] == 5
    assert summary["result_summary"] == (
        "Caption previous thumbnails: added 0, captioned 3, remaining 2 uncaptioned thumbnails"
    )


def test_caption_previous_default_limit_is_2000(monkeypatch):
    seen = {}

    def fake_caption(limit=None, deadline=None, **_kwargs):
        seen["limit"] = limit
        return {"captioned_now": 0, "caption_limit": limit, "remaining": 0, "stopped_for_time": False}

    monkeypatch.setattr("thumbnail_search.pipeline.caption_indexed_thumbnails", fake_caption)
    monkeypatch.setattr("thumbnail_search.pipeline.count_unfinished_captions", lambda video_ids=None: 12)
    monkeypatch.setattr("thumbnail_search.pipeline.stats", lambda: {"thumbnails": 12, "captioned": 0})
    monkeypatch.setattr("thumbnail_search.store.table_exists", lambda: False)

    summary = caption_previous_thumbnails()

    assert seen["limit"] == 2000
    assert summary["run_limit"] == 2000
    assert summary["added"] == 0
    assert summary["remaining"] == 12


def test_caption_previous_caps_at_limit_and_reports_remaining(caption_store, monkeypatch):
    def fake_describe(path: Path, video_id: str, force: bool = False):
        return {
            "caption": f"caption {video_id}",
            "labels": ["chart"],
            "curiosity_types": ["story"],
            "scroll_stoppers": ["face"],
        }

    monkeypatch.setattr("thumbnail_search.caption.describe_thumbnail", fake_describe)
    summary = caption_previous_thumbnails(limit=2)
    stored = fetch_videos(caption_store)
    captioned = [video_id for video_id, row in stored.items() if row["caption"]]
    missing = [video_id for video_id, row in stored.items() if not row["caption"]]

    assert summary["added"] == 0
    assert summary["captioned"] == 2
    assert summary["remaining"] == 4
    assert len(captioned) == 2
    assert len(missing) == 4
    assert len(stored) == 6
    assert summary["result_summary"] == (
        "Caption previous thumbnails: added 0, captioned 2, remaining 4 uncaptioned thumbnails"
    )


def test_caption_previous_early_stop_flushes_pending_and_prints_summary(caption_store, monkeypatch, capsys):
    clock = {"now": 1000.0}
    monkeypatch.setenv("THUMBNAIL_JOB_STARTED_AT", "1000")
    monkeypatch.setenv("THUMBNAIL_JOB_TIMEOUT_SECONDS", "90")
    monkeypatch.setenv("THUMBNAIL_JOB_SAVE_RESERVE_SECONDS", "20")
    monkeypatch.setattr("thumbnail_search.pipeline.time.time", lambda: clock["now"])

    def fake_describe(path: Path, video_id: str, force: bool = False):
        clock["now"] += 15
        return {
            "caption": f"caption {video_id}",
            "labels": ["chart"],
            "curiosity_types": ["story"],
            "scroll_stoppers": ["face"],
        }

    monkeypatch.setattr("thumbnail_search.caption.describe_thumbnail", fake_describe)
    from thumbnail_search.__main__ import main

    exit_code = main(["caption-previous", "--limit", "6"])
    captured = capsys.readouterr()
    stored = fetch_videos(caption_store)

    assert exit_code == 0
    assert stored["vid1"]["caption"] == "caption vid1"
    assert stored["vid4"]["caption"] == "caption vid4"
    assert stored["vid5"]["caption"] == "caption vid5"
    assert stored["vid6"]["caption"] == ""
    assert "Caption previous thumbnails: added 0, captioned 5, remaining 1 uncaptioned thumbnails" in captured.out
    assert '"stopped_for_time": true' in captured.out
    assert '"added": 0' in captured.out
    assert '"captioned": 5' in captured.out
    assert '"remaining": 1' in captured.out


def test_caption_uncaptioned_selects_missing_caption_or_missing_tags_and_skips_finished(
    caption_store, monkeypatch
):
    _seed_mixed_caption_rows()
    scanned = _track_caption_scan(monkeypatch)
    called: list[str] = []

    def fake_describe(path: Path, video_id: str, force: bool = False):
        called.append(video_id)
        return _described(video_id)

    monkeypatch.setattr("thumbnail_search.caption.describe_thumbnail", fake_describe)
    summary = caption_uncaptioned_thumbnails(limit=10)
    stored = fetch_videos(caption_store)

    assert set(called) == {"vid1", "vid5", "vid6"}
    assert stored["vid1"]["caption"] == "caption without tags"  # tags-only preserves caption
    assert stored["vid1"]["curiosity_types"] == ["story"]
    assert stored["vid5"]["caption"] == "caption vid5"
    assert stored["vid6"]["caption"] == "caption vid6"
    assert stored["vid2"]["caption"] == "fully done"
    assert stored["vid2"]["curiosity_types"] == ["story"]
    assert stored["vid2"]["scroll_stoppers"] == ["face"]
    assert stored["vid3"]["caption"] == "curiosity only"
    assert stored["vid3"]["curiosity_types"] == ["story"]
    assert stored["vid4"]["caption"] == "stopper only"
    assert stored["vid4"]["scroll_stoppers"] == ["face"]
    assert summary["action"] == "caption-uncaptioned"
    assert summary["added"] == 0
    assert summary["captioned"] == 3
    assert summary["remaining"] == 0
    assert summary["only_unfinished"] is True
    assert summary["result_summary"] == (
        "Caption uncaptioned thumbnails: added 0, captioned 3, "
        "remaining 0 not-fully-captioned thumbnails"
    )


def test_caption_previous_still_scans_fully_captioned_rows(caption_store, monkeypatch):
    _seed_mixed_caption_rows()
    scanned = _track_caption_scan(monkeypatch)
    called: list[str] = []

    def fake_describe(path: Path, video_id: str, force: bool = False):
        called.append(video_id)
        return _described(video_id)

    monkeypatch.setattr("thumbnail_search.caption.describe_thumbnail", fake_describe)
    summary = caption_previous_thumbnails(limit=10)
    stored = fetch_videos(caption_store)

    assert set(called) == {"vid1", "vid5", "vid6"}
    assert stored["vid2"]["caption"] == "fully done"
    assert stored["vid3"]["caption"] == "curiosity only"
    assert stored["vid4"]["caption"] == "stopper only"
    assert summary["action"] == "caption-previous"
    assert summary["only_unfinished"] is False
    assert summary["captioned"] == 3
    assert summary["remaining"] == 0
    assert summary["result_summary"] == (
        "Caption previous thumbnails: added 0, captioned 3, remaining 0 uncaptioned thumbnails"
    )


def test_caption_uncaptioned_caps_at_limit_and_counts_not_fully_captioned(caption_store, monkeypatch):
    _seed_mixed_caption_rows()
    scanned = _track_caption_scan(monkeypatch)

    def fake_describe(path: Path, video_id: str, force: bool = False):
        return _described(video_id)

    monkeypatch.setattr("thumbnail_search.caption.describe_thumbnail", fake_describe)
    summary = caption_uncaptioned_thumbnails(limit=1)
    stored = fetch_videos(caption_store)
    unfinished = [video_id for video_id, row in stored.items() if row_needs_caption(row)]

    assert summary["captioned"] == 1
    assert summary["remaining"] == 2
    assert len(unfinished) == 2
    assert stored["vid2"]["caption"] == "fully done"
    assert summary["result_summary"] == (
        "Caption uncaptioned thumbnails: added 0, captioned 1, "
        "remaining 2 not-fully-captioned thumbnails"
    )


def test_caption_uncaptioned_does_not_add_thumbnails(monkeypatch):
    indexed = {"called": False}

    def fail_index(*_args, **_kwargs):
        indexed["called"] = True
        raise AssertionError("caption-uncaptioned must not index new thumbnails")

    def fail_rss(*_args, **_kwargs):
        raise AssertionError("caption-uncaptioned must not fetch RSS uploads")

    def fake_caption(limit=None, deadline=None, only_unfinished=False, **_kwargs):
        assert only_unfinished is True
        return {"captioned_now": 3, "caption_limit": limit, "remaining": 2, "stopped_for_time": False}

    monkeypatch.setattr("thumbnail_search.pipeline.caption_indexed_thumbnails", fake_caption)
    monkeypatch.setattr("thumbnail_search.pipeline.count_unfinished_captions", lambda video_ids=None: 2)
    monkeypatch.setattr("thumbnail_search.pipeline.stats", lambda: {"thumbnails": 10, "captioned": 8})
    monkeypatch.setattr("thumbnail_search.pipeline.index_videos", fail_index)
    monkeypatch.setattr("thumbnail_search.rss.update_from_rss", fail_rss)
    monkeypatch.setattr("thumbnail_search.store.table_exists", lambda: False)

    summary = caption_uncaptioned_thumbnails(limit=5)

    assert indexed["called"] is False
    assert summary["action"] == "caption-uncaptioned"
    assert summary["added"] == 0
    assert summary["captioned"] == 3
    assert summary["remaining"] == 2
    assert summary["run_limit"] == 5
    assert summary["only_unfinished"] is True
    assert summary["result_summary"] == (
        "Caption uncaptioned thumbnails: added 0, captioned 3, "
        "remaining 2 not-fully-captioned thumbnails"
    )


def test_caption_uncaptioned_default_limit_is_2000(monkeypatch):
    seen = {}

    def fake_caption(limit=None, deadline=None, only_unfinished=False, **_kwargs):
        seen["limit"] = limit
        seen["only_unfinished"] = only_unfinished
        return {"captioned_now": 0, "caption_limit": limit, "remaining": 0, "stopped_for_time": False}

    monkeypatch.setattr("thumbnail_search.pipeline.caption_indexed_thumbnails", fake_caption)
    monkeypatch.setattr("thumbnail_search.pipeline.count_unfinished_captions", lambda video_ids=None: 12)
    monkeypatch.setattr("thumbnail_search.pipeline.stats", lambda: {"thumbnails": 12, "captioned": 0})
    monkeypatch.setattr("thumbnail_search.store.table_exists", lambda: False)

    summary = caption_uncaptioned_thumbnails()

    assert seen["limit"] == 2000
    assert seen["only_unfinished"] is True
    assert summary["run_limit"] == 2000
    assert summary["added"] == 0
    assert summary["remaining"] == 12


def test_caption_uncaptioned_early_stop_skips_finished_rows_and_prints_summary(
    caption_store, monkeypatch, capsys
):
    _seed_mixed_caption_rows()
    clock = {"now": 1000.0}
    called: list[str] = []
    monkeypatch.setenv("THUMBNAIL_JOB_STARTED_AT", "1000")
    monkeypatch.setenv("THUMBNAIL_JOB_TIMEOUT_SECONDS", "50")
    monkeypatch.setenv("THUMBNAIL_JOB_SAVE_RESERVE_SECONDS", "20")
    monkeypatch.setattr("thumbnail_search.pipeline.time.time", lambda: clock["now"])

    def fake_describe(path: Path, video_id: str, force: bool = False):
        called.append(video_id)
        clock["now"] += 15
        return _described(video_id)

    monkeypatch.setattr("thumbnail_search.caption.describe_thumbnail", fake_describe)
    from thumbnail_search.__main__ import main

    exit_code = main(["caption-uncaptioned", "--limit", "6"])
    captured = capsys.readouterr()
    stored = fetch_videos(caption_store)

    assert exit_code == 0
    assert "vid2" not in called
    assert "vid3" not in called
    assert "vid4" not in called
    assert set(called) <= {"vid1", "vid5", "vid6"}
    assert len(called) == 2
    assert stored["vid2"]["caption"] == "fully done"
    assert stored["vid3"]["caption"] == "curiosity only"
    assert stored["vid4"]["caption"] == "stopper only"
    assert (
        "Caption uncaptioned thumbnails: added 0, captioned 2, "
        "remaining 1 not-fully-captioned thumbnails"
    ) in captured.out
    assert '"stopped_for_time": true' in captured.out
    assert '"added": 0' in captured.out
    assert '"captioned": 2' in captured.out
    assert '"remaining": 1' in captured.out


def test_caption_video_ids_leaves_other_uncaptioned_rows_alone(caption_store, monkeypatch):
    def fake_describe(path: Path, video_id: str, force: bool = False):
        return {
            "caption": f"caption {video_id}",
            "labels": ["chart"],
            "curiosity_types": ["story"],
            "scroll_stoppers": ["face"],
        }

    monkeypatch.setattr("thumbnail_search.caption.describe_thumbnail", fake_describe)
    summary = caption_indexed_thumbnails(video_ids={"vid1", "vid2"})
    stored = fetch_videos(caption_store)

    assert summary["captioned_now"] == 2
    assert stored["vid1"]["caption"] == "caption vid1"
    assert stored["vid2"]["caption"] == "caption vid2"
    assert stored["vid3"]["caption"] == ""
    assert stored["vid6"]["caption"] == ""
    assert summary["remaining"] == 0


def _workflow_text(name: str) -> str:
    return (WORKFLOW_DIR / name).read_text()


def _active_lines(text: str) -> list[str]:
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(line)
    return lines


def test_split_workflows_are_manual_share_concurrency_and_keep_the_cap():
    caption = _workflow_text("thumbnail-search-caption-previous.yml")
    uncaptioned = _workflow_text("thumbnail-search-caption-uncaptioned.yml")
    add = _workflow_text("thumbnail-search-add-thumbnails.yml")
    names = {path.name for path in WORKFLOW_DIR.glob("*.yml")}

    assert "thumbnail-search-daily.yml" not in names
    assert "name: Caption previous thumbnails" in caption
    assert "name: Caption uncaptioned thumbnails" in uncaptioned
    assert "name: Add new thumbnails" in add
    assert "caption-uncaptioned" not in caption
    assert "caption-previous" not in "\n".join(_active_lines(uncaptioned))
    assert "- name: Add up to 5,000 new thumbnails" in add
    assert "Add and caption" not in add

    for text, command in (
        (caption, "python -m thumbnail_search caption-previous --limit 2000 --until-done"),
        (uncaptioned, "python -m thumbnail_search caption-uncaptioned --limit 2000 --until-done"),
        (add, "python -m thumbnail_search add-thumbnails --limit 5000"),
    ):
        active = "\n".join(_active_lines(text))
        assert "workflow_dispatch:" in active
        assert "schedule:" not in active
        assert "group: thumbnail-r2-index-writer" in active
        assert "cancel-in-progress: false" in active
        assert "timeout-minutes: 360" in active
        assert "THUMBNAIL_JOB_STARTED_AT" in active
        assert 'THUMBNAIL_JOB_SAVE_RESERVE_SECONDS: "1200"' in active
        assert command in active
        assert "update-rss" not in active

    caption_active = "\n".join(_active_lines(caption))
    uncaptioned_active = "\n".join(_active_lines(uncaptioned))
    assert "--limit 500" not in caption_active
    assert "--limit 500" not in uncaptioned_active
    assert "--limit 400" not in "\n".join(_active_lines(add))


def _job_level_env_block(text: str) -> str:
    """Return the job-level `env:` block before the first `steps:` list."""
    active = "\n".join(_active_lines(text))
    marker = "\n    env:\n"
    start = active.find(marker)
    assert start != -1
    rest = active[start + len(marker) :]
    end = rest.find("\n    steps:")
    assert end != -1
    return rest[:end]


def test_data_workflows_keep_secrets_off_job_env():
    secret_names = (
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "NVIDIA_API_KEY",
        "OPENROUTER_API_KEY",
        "R2_ACCOUNT_ID",
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
        "THUMBNAIL_LANCEDB_URI",
    )
    for name in (
        "thumbnail-search-caption-previous.yml",
        "thumbnail-search-caption-uncaptioned.yml",
        "thumbnail-search-add-thumbnails.yml",
        "thumbnail-search-label-shorts.yml",
        "thumbnail-search-prune-non-english.yml",
    ):
        job_env = _job_level_env_block(_workflow_text(name))
        for secret in secret_names:
            assert secret not in job_env


def test_add_thumbnails_workflow_is_index_only_without_gemini():
    add = _workflow_text("thumbnail-search-add-thumbnails.yml")
    active = "\n".join(_active_lines(add))
    assert "GEMINI_API_KEY" not in active
    assert "GROQ_API_KEY" not in active
    assert "NVIDIA_API_KEY" not in active
    assert "OPENROUTER_API_KEY" not in active
    assert "pip install torch torchvision" in active
    assert "Cache model weights" in active


def test_caption_workflows_skip_torch_and_model_cache():
    for name in (
        "thumbnail-search-caption-previous.yml",
        "thumbnail-search-caption-uncaptioned.yml",
    ):
        active = "\n".join(_active_lines(_workflow_text(name)))
        assert "pip install torch" not in active
        assert "requirements.txt" not in active
        assert "Cache model weights" not in active
        assert "GEMINI_API_KEY" in active
        assert "GROQ_API_KEY" in active
        assert "NVIDIA_API_KEY" in active
        assert "OPENROUTER_API_KEY" in active
        assert "lancedb" in active


def test_ci_workflow_runs_pytest_without_r2_or_ai_secrets():
    ci = _workflow_text("ci.yml")
    active = "\n".join(_active_lines(ci))
    assert "name: CI" in ci
    assert "push:" in active
    assert "pull_request:" in active
    assert "pytest" in active
    assert "thumbnail-r2-index-writer" not in active
    assert "workflow_dispatch:" not in active
    for secret in (
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "NVIDIA_API_KEY",
        "OPENROUTER_API_KEY",
        "R2_ACCOUNT_ID",
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
        "THUMBNAIL_LANCEDB_URI",
    ):
        assert secret not in active


def test_pipeline_lazy_loads_embedder_and_ocr():
    import inspect

    import thumbnail_search.pipeline as pipeline

    assert "from thumbnail_search.embed import get_embedder" in inspect.getsource(pipeline.get_embedder)
    assert "from thumbnail_search.ocr import get_ocr" in inspect.getsource(pipeline.get_ocr)
