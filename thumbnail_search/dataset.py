from __future__ import annotations

import json
import random
from collections import defaultdict
from typing import Any, Iterable

from thumbnail_search.config import (
    DATASET_CONFIG,
    DATASET_ID,
    MIN_VIDEOS_PER_CHANNEL,
    SAMPLE_SEED,
)


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value != value:  # NaN
        return None
    text = str(value).strip()
    return text or None


def _as_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        if isinstance(value, float) and value != value:
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_category(value: Any) -> str | None:
    text = _as_text(value)
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return text
    if isinstance(parsed, list) and parsed:
        return str(parsed[0])
    if isinstance(parsed, str):
        return parsed
    return text


def normalize_video_row(row: dict[str, Any]) -> dict[str, Any] | None:
    video_id = _as_text(row.get("id"))
    channel_id = _as_text(row.get("channel_id"))
    if not video_id or not channel_id:
        return None
    return {
        "video_id": video_id,
        "title": _as_text(row.get("title")) or _as_text(row.get("fulltitle")) or "",
        "channel": _as_text(row.get("channel")) or _as_text(row.get("uploader")) or "",
        "channel_id": channel_id,
        "views": _as_int(row.get("view_count")),
        "upload_date": _as_text(row.get("upload_date")),
        "duration": _as_int(row.get("duration")),
        "language": _as_text(row.get("language")),
        "category": parse_category(row.get("categories")),
        "subscriber_count": _as_int(row.get("channel_follower_count")),
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "source": "dataset",
    }


def load_video_metadata() -> list[dict[str, Any]]:
    try:
        from datasets import load_dataset
    except Exception as exc:  # pragma: no cover - import error path
        raise RuntimeError(f"Failed to import Hugging Face datasets: {exc}") from exc

    try:
        dataset = load_dataset(DATASET_ID, DATASET_CONFIG, split="train")
    except Exception as exc:
        raise RuntimeError(
            f"Failed to download dataset {DATASET_ID} ({DATASET_CONFIG}): {exc}"
        ) from exc

    videos: list[dict[str, Any]] = []
    for row in dataset:
        normalized = normalize_video_row(dict(row))
        if normalized:
            videos.append(normalized)
    if not videos:
        raise RuntimeError(f"Dataset {DATASET_ID} ({DATASET_CONFIG}) contained no usable videos")
    return videos


def group_by_channel(videos: Iterable[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for video in videos:
        grouped[video["channel_id"]].append(video)
    return grouped


def sample_whole_channels(
    videos: list[dict[str, Any]],
    target: int,
    min_videos_per_channel: int = MIN_VIDEOS_PER_CHANNEL,
    seed: int = SAMPLE_SEED,
) -> list[dict[str, Any]]:
    """Sample entire channels until the thumbnail target is reached.

    Channels with fewer than ``min_videos_per_channel`` uploads in the source
    data are skipped so outlier scores can use a channel baseline.
    """
    grouped = group_by_channel(videos)
    eligible = [
        channel_id
        for channel_id, rows in grouped.items()
        if len(rows) >= min_videos_per_channel
    ]
    rng = random.Random(seed)
    rng.shuffle(eligible)

    selected: list[dict[str, Any]] = []
    for channel_id in eligible:
        selected.extend(grouped[channel_id])
        if len(selected) >= target:
            break
    return selected
