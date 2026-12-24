from __future__ import annotations

from statistics import median
from typing import Any

from thumbnail_search.config import OUTLIER_MIN_OTHERS, OUTLIER_WINDOW


def _sort_key(video: dict[str, Any]) -> tuple[str, str]:
    return (video.get("upload_date") or "", video.get("video_id") or "")


def compute_outlier_scores(
    videos: list[dict[str, Any]],
    window: int = OUTLIER_WINDOW,
    min_others: int = OUTLIER_MIN_OTHERS,
) -> dict[str, float | None]:
    """views / median views of about ``window`` recent uploads from the same channel."""
    by_channel: dict[str, list[dict[str, Any]]] = {}
    for video in videos:
        by_channel.setdefault(video["channel_id"], []).append(video)

    scores: dict[str, float | None] = {}
    for rows in by_channel.values():
        ordered = sorted(rows, key=_sort_key, reverse=True)
        for video in ordered:
            others = [
                other
                for other in ordered
                if other["video_id"] != video["video_id"] and other.get("views") is not None
            ][:window]
            views = video.get("views")
            if views is None or len(others) < min_others:
                scores[video["video_id"]] = None
                continue
            baseline = median(other["views"] for other in others)
            if not baseline:
                scores[video["video_id"]] = None
                continue
            scores[video["video_id"]] = float(views) / float(baseline)
    return scores
