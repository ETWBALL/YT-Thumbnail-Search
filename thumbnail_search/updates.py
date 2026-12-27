from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any

from thumbnail_search.caption import vision_available
from thumbnail_search.config import OUTLIER_CUTOFF, PENDING_PATH, VIEW_SETTLE_DAYS, ensure_data_dirs
from thumbnail_search.outlier import compute_outlier_scores
from thumbnail_search.tag_config import curiosity_slugs


def parse_upload_date(value: str | None) -> date | None:
    text = (value or "").replace("-", "")
    if len(text) != 8 or not text.isdigit():
        return None
    return date(int(text[:4]), int(text[4:6]), int(text[6:8]))


def days_since_upload(upload_date: str | None, today: date | None = None) -> int | None:
    parsed = parse_upload_date(upload_date)
    if parsed is None:
        return None
    return ((today or date.today()) - parsed).days


def load_pending(path=PENDING_PATH) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text())
    except json.JSONDecodeError:
        return []
    return payload if isinstance(payload, list) else []


def save_pending(rows: list[dict[str, Any]], path=PENDING_PATH) -> None:
    ensure_data_dirs()
    path.write_text(json.dumps(rows, indent=2, sort_keys=True) + "\n")


def favorite_uploads_to_keep(
    videos: list[dict[str, Any]],
    favorite_ids: set[str],
    known_ids: set[str],
) -> list[dict[str, Any]]:
    return [
        video
        for video in videos
        if video.get("channel_id") in favorite_ids and video.get("video_id") not in known_ids
    ]


def other_uploads_to_queue(
    videos: list[dict[str, Any]],
    favorite_ids: set[str],
    known_ids: set[str],
    pending_ids: set[str],
) -> list[dict[str, Any]]:
    queued = []
    for video in videos:
        video_id = video.get("video_id")
        if not video_id or video_id in known_ids or video_id in pending_ids:
            continue
        if video.get("channel_id") in favorite_ids:
            continue
        queued.append(video)
    return queued


def select_settled_outliers(
    pending: list[dict[str, Any]],
    channel_videos: list[dict[str, Any]],
    *,
    cutoff: float = OUTLIER_CUTOFF,
    settle_days: int = VIEW_SETTLE_DAYS,
    today: date | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (keep, still_waiting, rejected) for non-favorite pending uploads."""
    scores = compute_outlier_scores(channel_videos + pending)
    keep: list[dict[str, Any]] = []
    waiting: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for video in pending:
        age = days_since_upload(video.get("upload_date"), today=today)
        if age is None or age < settle_days:
            waiting.append(video)
            continue
        score = scores.get(video["video_id"])
        video = dict(video)
        video["outlier_score"] = score
        if score is not None and score > cutoff:
            keep.append(video)
        else:
            rejected.append(video)
    return keep, waiting, rejected


def thin_curiosity_report(
    rows: list[dict[str, Any]],
    *,
    key_available: bool | None = None,
) -> dict[str, Any]:
    available = vision_available() if key_available is None else key_available
    tagged = [row for row in rows if row.get("curiosity_types")]
    if not available or not tagged:
        return {
            "checked": False,
            "reason": (
                "Curiosity type balance could not be checked because no caption "
                "provider key (GEMINI_API_KEY, GROQ_API_KEY, NVIDIA_API_KEY, or "
                "OPENROUTER_API_KEY) is available or the kept thumbnails have no curiosity types."
            ),
            "counts": {},
            "thin_types": [],
        }
    counts = {slug: 0 for slug in curiosity_slugs()}
    for row in tagged:
        for slug in row.get("curiosity_types") or []:
            if slug in counts:
                counts[slug] += 1
    thin = [slug for slug, count in counts.items() if count == 0]
    return {
        "checked": True,
        "reason": None,
        "counts": counts,
        "thin_types": thin,
    }


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
