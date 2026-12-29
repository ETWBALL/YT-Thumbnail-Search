from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Callable

from thumbnail_search.channels import KEEP_ALL_TIERS, parse_channels
from thumbnail_search.config import (
    ADD_THUMBNAILS_LIMIT,
    BACKFILL_PER_CHANNEL,
    OUTLIER_CUTOFF,
    VIEW_SETTLE_DAYS,
)
from thumbnail_search.updates import select_settled_outliers

logger = logging.getLogger(__name__)

FetchUploads = Callable[[dict[str, str], int], list[dict[str, Any]]]


def _upload_date(entry: dict[str, Any]) -> str | None:
    upload_date = entry.get("upload_date")
    if upload_date:
        return str(upload_date).replace("-", "")
    timestamp = entry.get("timestamp") or entry.get("release_timestamp")
    if timestamp:
        try:
            return datetime.fromtimestamp(float(timestamp), tz=timezone.utc).strftime("%Y%m%d")
        except (TypeError, ValueError, OSError):
            return None
    return None


def entry_to_video(entry: dict[str, Any], registry_entry: dict[str, str]) -> dict[str, Any] | None:
    """Map one yt-dlp flat entry to the video dict shape index_videos expects."""
    video_id = entry.get("id")
    if not video_id or len(str(video_id)) != 11:
        return None
    video_id = str(video_id)
    duration = entry.get("duration")
    return {
        "video_id": video_id,
        "title": entry.get("title") or "",
        "channel": entry.get("channel") or entry.get("uploader") or registry_entry.get("channel_name") or "",
        "channel_id": registry_entry["channel_id"],
        "channel_handle": registry_entry.get("handle") or None,
        "views": entry.get("view_count"),
        "upload_date": _upload_date(entry),
        "duration": int(duration) if duration is not None else None,
        "language": None,
        "category": registry_entry.get("category") or None,
        "subscriber_count": entry.get("channel_follower_count"),
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "source": "backfill",
    }


def fetch_channel_uploads(registry_entry: dict[str, str], per_channel: int) -> list[dict[str, Any]]:
    """Most recent ``per_channel`` uploads via yt-dlp flat extraction (no API key)."""
    import yt_dlp  # lazy: only backfill/discovery need it

    url = f"https://www.youtube.com/channel/{registry_entry['channel_id']}/videos"
    options = {
        "extract_flat": "in_playlist",
        "playlistend": per_channel,
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": 30,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False) or {}
    videos = []
    for entry in info.get("entries") or []:
        if not entry:
            continue
        video = entry_to_video(entry, registry_entry)
        if video:
            videos.append(video)
    return videos[:per_channel]


def _priority(video: dict[str, Any]) -> tuple[float, float]:
    score = video.get("outlier_score")
    return (float(score) if score is not None else 0.0, float(video.get("views") or 0))


def backfill_thumbnails(
    limit: int = ADD_THUMBNAILS_LIMIT,
    per_channel: int = BACKFILL_PER_CHANNEL,
    *,
    fetch: FetchUploads | None = None,
    entries: list[dict[str, str]] | None = None,
    known_ids: set[str] | None = None,
    channel_context: Callable[[str], list[dict[str, Any]]] | None = None,
    index_fn: Callable[..., dict[str, Any]] | None = None,
    workers: int = 8,
) -> dict[str, Any]:
    """Index older catalog uploads beyond the RSS window, up to ``limit``.

    Keep-all tiers (tier1/niche) keep everything; tier2/3 must pass the same
    settle + outlier cutoff as the RSS path (backfill videos are old, so the
    settle check passes whenever an upload date is known). Resumable by
    dedupe against the index: a later run re-fetches the same window and
    skips what is already indexed, so raising --per-channel digs deeper.
    New rows are indexed uncaptioned; caption jobs fill them later.
    """
    if limit < 1 or per_channel < 1:
        raise ValueError("limit and per_channel must be at least 1")
    fetch = fetch or fetch_channel_uploads
    registry = entries if entries is not None else parse_channels()
    targets = [entry for entry in registry if entry.get("channel_id")]
    skipped_no_id = len(registry) - len(targets)

    if known_ids is None:
        from thumbnail_search.store import existing_video_ids

        known_ids = existing_video_ids()

    fetched: list[tuple[dict[str, str], dict[str, Any]]] = []
    fetch_errors = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(fetch, entry, per_channel): entry for entry in targets}
        for future in as_completed(futures):
            entry = futures[future]
            try:
                videos = future.result()
            except Exception as exc:  # one bad channel must not kill the run
                fetch_errors += 1
                logger.warning("backfill fetch failed channel=%s error=%s", entry["channel_id"], exc)
                continue
            fetched.extend((entry, video) for video in videos)

    candidates = len(fetched)
    already_known = 0
    seen: set[str] = set()
    keep_all: list[dict[str, Any]] = []
    outlier_candidates: list[dict[str, Any]] = []
    for entry, video in fetched:
        video_id = video["video_id"]
        if video_id in known_ids or video_id in seen:
            already_known += 1
            continue
        seen.add(video_id)
        if entry.get("tier") in KEEP_ALL_TIERS:
            keep_all.append(video)
        else:
            outlier_candidates.append(video)

    context: list[dict[str, Any]] = []
    if outlier_candidates:
        if channel_context is None:
            from thumbnail_search.store import fetch_channel_videos, table_exists

            channel_context = fetch_channel_videos if table_exists() else (lambda _cid: [])
        for channel_id in {video["channel_id"] for video in outlier_candidates}:
            try:
                context.extend(channel_context(channel_id))
            except Exception as exc:
                logger.warning("backfill context failed channel=%s error=%s", channel_id, exc)
    kept_outliers, waiting, rejected = select_settled_outliers(
        outlier_candidates,
        context,
        cutoff=OUTLIER_CUTOFF,
        settle_days=VIEW_SETTLE_DAYS,
    )

    keep_all.sort(key=lambda v: float(v.get("views") or 0), reverse=True)
    kept_outliers.sort(key=_priority, reverse=True)
    kept = keep_all + kept_outliers
    to_index = kept[:limit]
    deferred = kept[limit:]

    indexed_now = 0
    deferred_for_time = 0
    if to_index:
        if index_fn is None:
            from thumbnail_search.pipeline import index_videos, job_deadline_epoch

            def index_fn(videos: list[dict[str, Any]]) -> dict[str, Any]:  # type: ignore[misc]
                return index_videos(
                    videos,
                    overwrite=False,
                    deadline=job_deadline_epoch(),
                    caption=False,
                )

        # Existing rows for the same channels give index_videos the context
        # it needs to compute outlier scores for the new rows.
        index_context: list[dict[str, Any]] = []
        if channel_context is not None:
            for channel_id in {video["channel_id"] for video in to_index}:
                try:
                    index_context.extend(channel_context(channel_id))
                except Exception:
                    pass
        result = index_fn(index_context + to_index)
        indexed_now = int(result.get("indexed_now", 0) or 0)
        deferred_for_time = len(result.get("deferred_for_time") or [])

    summary = {
        "action": "backfill",
        "channels_checked": len(targets),
        "channels_skipped_no_id": skipped_no_id,
        "fetch_errors": fetch_errors,
        "per_channel": per_channel,
        "candidates": candidates,
        "already_known": already_known,
        "keep_all_kept": len(keep_all),
        "outlier_kept": len(kept_outliers),
        "waiting_for_settle": len(waiting),
        "rejected_below_cutoff": len(rejected),
        "kept": len(kept),
        "indexed_now": indexed_now,
        "added": indexed_now,
        "deferred_by_limit": len(deferred),
        "deferred_for_time": deferred_for_time,
        "run_limit": limit,
        "result_summary": (
            f"Backfill: indexed {indexed_now} of {len(kept)} kept "
            f"({candidates} candidates, {already_known} already known, "
            f"{len(deferred)} deferred by limit, {fetch_errors} channel fetch errors)"
        ),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    return summary
