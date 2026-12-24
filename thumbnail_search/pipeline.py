from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from tqdm import tqdm

from thumbnail_search.config import (
    CHANNELS_PATH,
    DEFAULT_TARGET,
    INDEX_BATCH_SIZE,
    MANIFEST_PATH,
    MIN_VIDEOS_PER_CHANNEL,
    ensure_data_dirs,
)
from thumbnail_search.caption import describe_thumbnail, vision_status
from thumbnail_search.dataset import load_video_metadata, sample_whole_channels
from thumbnail_search.download import download_thumbnails
from thumbnail_search.embed import get_embedder
from thumbnail_search.ocr import get_ocr
from thumbnail_search.outlier import compute_outlier_scores
from thumbnail_search.store import existing_video_ids, stats, write_records


def _write_json(path, payload) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def index_videos(
    videos: list[dict[str, Any]],
    overwrite: bool = False,
) -> dict[str, Any]:
    ensure_data_dirs()
    already = set() if overwrite else existing_video_ids()
    pending = [video for video in videos if video["video_id"] not in already]
    if not pending:
        summary = stats()
        summary["indexed_now"] = 0
        return summary

    outlier_scores = compute_outlier_scores(videos)
    paths = download_thumbnails([video["video_id"] for video in pending])
    embedder = get_embedder()
    ocr = get_ocr()
    caption_status = vision_status()

    indexed = 0
    failed = 0
    caption_failures = 0
    batch: list[dict[str, Any]] = []
    first_write = overwrite or not already

    usable = [video for video in pending if video["video_id"] in paths]
    for start in tqdm(range(0, len(usable), INDEX_BATCH_SIZE), desc="Embedding and OCR"):
        chunk = usable[start : start + INDEX_BATCH_SIZE]
        chunk_paths = [paths[video["video_id"]] for video in chunk]
        try:
            embeddings = embedder.embed_images(chunk_paths)
        except Exception as exc:
            raise RuntimeError(f"Embedding failed: {exc}") from exc

        for video, embedding, path in zip(chunk, embeddings, chunk_paths):
            try:
                ocr_text = ocr.read(path)
            except Exception:
                ocr_text = ""
                failed += 1
            caption = ""
            labels: list[str] = []
            if caption_status.get("available"):
                try:
                    caption, labels = describe_thumbnail(path, video_id=video["video_id"])
                except Exception:
                    caption_failures += 1
            record = {
                **video,
                "ocr_text": ocr_text,
                "caption": caption,
                "labels": labels,
                "outlier_score": outlier_scores.get(video["video_id"]),
                "embedding": embedding.astype("float32").tolist(),
            }
            batch.append(record)

        if batch:
            write_records(batch, overwrite=first_write)
            first_write = False
            indexed += len(batch)
            batch = []

    channels = sorted({video["channel_id"] for video in videos})
    _write_json(
        CHANNELS_PATH,
        {
            "channel_ids": channels,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    summary = stats()
    summary.update(
        {
            "indexed_now": indexed,
            "download_failures": len(pending) - len(paths),
            "ocr_failures": failed,
            "caption_failures": caption_failures,
            "vision": caption_status,
            "requested": len(videos),
        }
    )
    _write_json(
        MANIFEST_PATH,
        {
            **summary,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    return summary


def build_index(
    target: int = DEFAULT_TARGET,
    min_videos_per_channel: int = MIN_VIDEOS_PER_CHANNEL,
    overwrite: bool = False,
) -> dict[str, Any]:
    videos = load_video_metadata()
    sampled = sample_whole_channels(
        videos,
        target=target,
        min_videos_per_channel=min_videos_per_channel,
    )
    if not sampled:
        raise RuntimeError("Channel sampling produced no videos")
    summary = index_videos(sampled, overwrite=overwrite)
    summary["sampled_videos"] = len(sampled)
    summary["sampled_channels"] = len({video["channel_id"] for video in sampled})
    return summary


def caption_indexed_thumbnails() -> dict[str, Any]:
    from thumbnail_search.caption import describe_thumbnail, vision_status
    from thumbnail_search.download import thumbnail_path
    from thumbnail_search.store import open_table, rebuild_fts, update_caption

    status = vision_status()
    table = open_table()
    rows = table.search().select(["video_id", "caption"]).limit(table.count_rows()).to_list()
    updated = 0
    skipped = 0
    failures = 0
    for row in rows:
        video_id = row["video_id"]
        if row.get("caption"):
            skipped += 1
            continue
        path = thumbnail_path(video_id)
        if not path.exists():
            failures += 1
            continue
        if not status.get("available"):
            skipped += 1
            continue
        try:
            caption, labels = describe_thumbnail(path, video_id=video_id)
        except Exception:
            failures += 1
            continue
        update_caption(video_id, caption, labels)
        updated += 1
    if updated:
        rebuild_fts(open_table())
    summary = stats()
    summary.update(
        {
            "captioned_now": updated,
            "skipped": skipped,
            "caption_failures": failures,
            "vision": status,
        }
    )
    return summary
