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
from thumbnail_search.favorites import parse_favorites
from thumbnail_search.handles import handle_key
from thumbnail_search.language import (
    annotate_detected_english,
    detect_channel_language,
    favorite_handle_keys,
    is_english_channel,
    is_english_row,
    is_favorite_channel,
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


def filter_english_dataset_videos(
    videos: list[dict[str, Any]],
    *,
    favorite_ids: set[str] | None = None,
    favorite_names: set[str] | None = None,
    favorite_handles: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Keep English channels/videos and every favorite-channel upload.

    Favorites match by channel ID or @handle, not by display name.
    """
    fav_ids = set(favorite_ids or ())
    fav_handles = set(favorite_handles or ()) | favorite_handle_keys(parse_favorites())
    for value in favorite_names or ():
        key = handle_key(value)
        if key:
            fav_handles.add(key)
    grouped = group_by_channel(videos)
    kept: list[dict[str, Any]] = []
    for channel_id, rows in grouped.items():
        channel_name = next((row.get("channel") for row in rows if row.get("channel")), "")
        channel_handle = next((row.get("channel_handle") for row in rows if row.get("channel_handle")), None)
        if is_favorite_channel(
            channel_id=channel_id,
            channel_name=channel_name,
            channel_handle=channel_handle,
            favorite_ids=fav_ids,
            favorite_handles=fav_handles,
        ):
            kept.extend(annotate_detected_english(row) for row in rows)
            continue
        if not is_english_channel(rows, default_when_unknown=True):
            continue
        channel_lang = detect_channel_language(rows) or "en"
        for row in rows:
            if not is_english_row(row, channel_language=channel_lang, default_when_unknown=True):
                continue
            kept.append(annotate_detected_english(row, channel_language=channel_lang))
    return kept


def sample_whole_channels(
    videos: list[dict[str, Any]],
    target: int,
    min_videos_per_channel: int = MIN_VIDEOS_PER_CHANNEL,
    seed: int = SAMPLE_SEED,
    *,
    favorite_ids: set[str] | None = None,
    favorite_names: set[str] | None = None,
    favorite_handles: set[str] | None = None,
    english_only: bool = True,
) -> list[dict[str, Any]]:
    """Sample entire channels until the thumbnail target is reached.

    Channels with fewer than ``min_videos_per_channel`` uploads in the source
    data are skipped so outlier scores can use a channel baseline. When
    ``english_only`` is true, non-English channels and videos are skipped;
    favorite channels are always kept.
    """
    pool = (
        filter_english_dataset_videos(
            videos,
            favorite_ids=favorite_ids,
            favorite_names=favorite_names,
            favorite_handles=favorite_handles,
        )
        if english_only
        else videos
    )
    grouped = group_by_channel(pool)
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
