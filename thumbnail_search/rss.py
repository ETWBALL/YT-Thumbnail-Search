from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any
from xml.etree import ElementTree

import feedparser
import httpx

from thumbnail_search.caption import vision_available
from thumbnail_search.channels import merge_tracked_channels, resolve_channels
from thumbnail_search.config import (
    ADD_THUMBNAILS_LIMIT,
    CHANNELS_PATH,
    OUTLIER_CUTOFF,
    RSS_INTERVAL_HOURS,
    VIEW_SETTLE_DAYS,
)
from thumbnail_search.favorites import handles_from_resolved, parse_favorites, resolve_favorites
from thumbnail_search.handles import lookup_handle_by_channel_id, normalize_handle
from thumbnail_search.language import favorite_handle_keys, filter_english_videos
from thumbnail_search.pipeline import (
    caption_indexed_thumbnails,
    count_unfinished_captions,
    index_videos,
    job_deadline_epoch,
)
from thumbnail_search.store import (
    StorageConfigError,
    existing_video_ids,
    fetch_channel_videos,
    open_table,
    stats,
    table_exists,
)
from thumbnail_search.updates import (
    favorite_uploads_to_keep,
    load_pending,
    other_uploads_to_queue,
    save_pending,
    select_settled_outliers,
    thin_curiosity_report,
)

ATOM = "{http://www.w3.org/2005/Atom}"
YT = "{http://www.youtube.com/xml/schemas/2015}"
MEDIA = "{http://search.yahoo.com/mrss/}"
RSS_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"


def load_tracked_channels() -> list[str]:
    if CHANNELS_PATH.exists():
        payload = json.loads(CHANNELS_PATH.read_text())
        return list(payload.get("channel_ids") or [])
    table = open_table()
    rows = table.search().select(["channel_id"]).limit(table.count_rows()).to_list()
    return sorted({row["channel_id"] for row in rows})


def _parse_views(entry: ElementTree.Element) -> int | None:
    stats_el = entry.find(f"{MEDIA}group/{MEDIA}community/{MEDIA}statistics")
    if stats_el is None:
        return None
    views = stats_el.attrib.get("views")
    try:
        return int(views) if views is not None else None
    except ValueError:
        return None


def fetch_channel_feed(channel_id: str) -> list[dict[str, Any]]:
    url = RSS_URL.format(channel_id=channel_id)
    response = httpx.get(url, timeout=20.0, follow_redirects=True)
    response.raise_for_status()
    root = ElementTree.fromstring(response.content)
    channel_name = (root.findtext(f"{ATOM}title") or "").strip()
    videos: list[dict[str, Any]] = []
    for entry in root.findall(f"{ATOM}entry"):
        video_id = (entry.findtext(f"{YT}videoId") or "").strip()
        if not video_id:
            continue
        published = (entry.findtext(f"{ATOM}published") or "")[:10].replace("-", "")
        videos.append(
            {
                "video_id": video_id,
                "title": (entry.findtext(f"{ATOM}title") or "").strip(),
                "channel": channel_name,
                "channel_id": channel_id,
                "views": _parse_views(entry),
                "upload_date": published or None,
                "duration": None,
                "language": None,
                "category": None,
                "subscriber_count": None,
                "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                "source": "rss",
            }
        )
    if videos:
        return _attach_handle(videos, channel_id, root)

    parsed = feedparser.parse(response.content)
    for entry in parsed.entries:
        video_id = getattr(entry, "yt_videoid", None)
        if not video_id:
            continue
        videos.append(
            {
                "video_id": video_id,
                "title": getattr(entry, "title", "") or "",
                "channel": channel_name or getattr(entry, "author", "") or "",
                "channel_id": channel_id,
                "views": None,
                "upload_date": None,
                "duration": None,
                "language": None,
                "category": None,
                "subscriber_count": None,
                "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                "source": "rss",
            }
        )
    return _attach_handle(videos, channel_id, root)


def _feed_handle(root: ElementTree.Element) -> str | None:
    for link in root.findall(f"{ATOM}link"):
        handle = normalize_handle(link.attrib.get("href"))
        if handle:
            return handle
    author_uri = root.findtext(f"{ATOM}author/{ATOM}uri")
    return normalize_handle(author_uri)


def _attach_handle(
    videos: list[dict[str, Any]],
    channel_id: str,
    root: ElementTree.Element | None = None,
) -> list[dict[str, Any]]:
    """Set channel_handle from the feed URL or a channel-ID lookup.

    The lookup uses the channel ID only. It does not search by display name.
    """
    handle = _feed_handle(root) if root is not None else None
    if not handle:
        try:
            handle = lookup_handle_by_channel_id(channel_id)
        except Exception:
            handle = None
    handle = normalize_handle(handle)
    if handle:
        for video in videos:
            if not video.get("channel_handle"):
                video["channel_handle"] = handle
    return videos


def _enrich(video: dict[str, Any], existing_channel: list[dict[str, Any]]) -> dict[str, Any]:
    video = dict(video)
    video["subscriber_count"] = next(
        (row.get("subscriber_count") for row in existing_channel if row.get("subscriber_count") is not None),
        None,
    )
    if not video.get("language"):
        video["language"] = next((row.get("language") for row in existing_channel if row.get("language")), None)
    video["category"] = next((row.get("category") for row in existing_channel if row.get("category")), None)
    return video


def _result_summary(action: str, added: int, captioned: int, remaining: int, remaining_label: str) -> str:
    return f"{action}: added {added}, captioned {captioned}, remaining {remaining} {remaining_label}"


def _add_result_summary(added: int, remaining: int) -> str:
    return f"Add new thumbnails: added {added}, remaining {remaining} new uploads"


def update_from_rss(
    channel_ids: list[str] | None = None,
    limit: int | None = None,
    *,
    caption_new_only: bool = False,
) -> dict[str, Any]:
    if limit is not None and limit < 1:
        raise ValueError("limit must be at least 1")
    favorites = resolve_favorites()
    favorite_ids = set(favorites.get("channel_ids") or [])
    known_handles = handles_from_resolved(favorites.get("resolved"))
    favorite_handles = favorite_handle_keys(parse_favorites())
    for handle in known_handles.values():
        key = normalize_handle(handle)
        if key:
            favorite_handles.add(key[1:].lower())
    # Tiered registry (channels.csv): Tier 1 + niche keep every upload like
    # favorites; Tier 2 + Tier 3 use the pending/outlier path below. Registry
    # channels were English-filtered or handpicked, and RSS rows carry no
    # language, so they bypass the English filter the same way favorites do.
    registry = resolve_channels()
    registry_ids = set(registry.get("channel_ids") or [])
    keep_all_ids = favorite_ids | set(registry.get("keep_all_ids") or [])
    english_bypass_ids = favorite_ids | registry_ids
    english_bypass_handles = favorite_handles | favorite_handle_keys(
        [entry["handle"] for entry in registry.get("entries") or [] if entry.get("handle")]
    )
    for entry in registry.get("entries") or []:
        handle = normalize_handle(entry.get("handle"))
        if entry.get("channel_id") and handle:
            known_handles.setdefault(entry["channel_id"], handle)
    tracked = merge_tracked_channels(
        channel_ids or load_tracked_channels(),
        favorite_ids,
        registry.get("channel_ids") or [],
    )
    known = existing_video_ids()
    pending = load_pending()
    pending_ids = {row["video_id"] for row in pending}
    feed_errors: list[dict[str, str]] = []
    feeds: dict[str, list[dict[str, Any]]] = {}
    skipped_non_english = 0

    for channel_id in tracked:
        try:
            feeds[channel_id] = fetch_channel_feed(channel_id)
        except Exception as exc:
            feed_errors.append({"channel_id": channel_id, "error": str(exc)})

    favorite_new: list[dict[str, Any]] = []
    newly_queued: list[dict[str, Any]] = []
    latest_by_id: dict[str, dict[str, Any]] = {}
    for channel_id, feed_videos in feeds.items():
        known_handle = known_handles.get(channel_id)
        if known_handle:
            for video in feed_videos:
                video["channel_handle"] = known_handle
        existing_channel = fetch_channel_videos(channel_id) if known else []
        enriched = [_enrich(video, existing_channel) for video in feed_videos]
        filtered = filter_english_videos(
            enriched,
            existing_channel,
            favorite_ids=english_bypass_ids,
            favorite_handles=english_bypass_handles,
        )
        skipped_non_english += max(0, len(enriched) - len(filtered))
        for video in filtered:
            latest_by_id[video["video_id"]] = video
        favorite_new.extend(favorite_uploads_to_keep(filtered, keep_all_ids, known))
        newly_queued.extend(other_uploads_to_queue(filtered, keep_all_ids, known, pending_ids))

    for video in newly_queued:
        pending.append(video)
        pending_ids.add(video["video_id"])

    pending_by_channel: dict[str, list[dict[str, Any]]] = {}
    for video in pending:
        latest = latest_by_id.get(video["video_id"])
        if latest:
            video = {
                **video,
                "views": latest.get("views", video.get("views")),
                "title": latest.get("title") or video.get("title"),
                "language": latest.get("language", video.get("language")),
            }
        pending_by_channel.setdefault(video["channel_id"], []).append(video)

    refreshed_pending: list[dict[str, Any]] = []
    channel_cache: dict[str, list[dict[str, Any]]] = {}
    for channel_id, channel_pending in pending_by_channel.items():
        if known and channel_id not in channel_cache:
            channel_cache[channel_id] = fetch_channel_videos(channel_id)
        existing_channel = channel_cache.get(channel_id, [])
        filtered_pending = filter_english_videos(
            channel_pending,
            existing_channel,
            favorite_ids=english_bypass_ids,
            favorite_handles=english_bypass_handles,
        )
        skipped_non_english += max(0, len(channel_pending) - len(filtered_pending))
        refreshed_pending.extend(filtered_pending)

    channel_context: list[dict[str, Any]] = []
    for channel_id in {video["channel_id"] for video in refreshed_pending}:
        if channel_id not in channel_cache:
            channel_cache[channel_id] = fetch_channel_videos(channel_id) if known else []
        channel_context.extend(channel_cache[channel_id])
    keep, waiting, rejected = select_settled_outliers(
        refreshed_pending,
        channel_context,
        cutoff=OUTLIER_CUTOFF,
        settle_days=VIEW_SETTLE_DAYS,
    )
    save_pending(waiting)

    to_index = favorite_new + keep
    deferred_by_limit: list[dict[str, Any]] = []
    if limit is not None and len(to_index) > limit:
        deferred_by_limit = to_index[limit:]
        to_index = to_index[:limit]
        waiting_ids = {video["video_id"] for video in waiting}
        for video in deferred_by_limit:
            if video["video_id"] not in waiting_ids:
                waiting.append(video)
                waiting_ids.add(video["video_id"])
        save_pending(waiting)

    known_before = set(known)
    indexed = {"indexed_now": 0}
    if to_index:
        context: list[dict[str, Any]] = []
        for channel_id in {video["channel_id"] for video in to_index}:
            context.extend(fetch_channel_videos(channel_id))
        # add-thumbnails (caption_new_only) indexes without captioning; caption jobs fill later.
        indexed = index_videos(
            context + to_index,
            overwrite=False,
            deadline=job_deadline_epoch(),
            caption=not caption_new_only,
        )

    deferred_for_time_ids = set(indexed.get("deferred_for_time") or [])
    if deferred_for_time_ids:
        waiting_ids = {video["video_id"] for video in waiting}
        for video in to_index:
            if video["video_id"] in deferred_for_time_ids and video["video_id"] not in waiting_ids:
                waiting.append(video)
                waiting_ids.add(video["video_id"])
        save_pending(waiting)

    newly_indexed_ids = (
        (existing_video_ids() | {video["video_id"] for video in to_index}) - known_before - deferred_for_time_ids
    )
    caption_summary = None
    if caption_new_only:
        # Index only. Leave new rows uncaptioned for caption-uncaptioned / caption-previous.
        caption_summary = None
    elif vision_available():
        indexed_now = indexed.get("indexed_now", 0)
        caption_limit = None if limit is None else max(0, limit - indexed_now)
        if caption_limit is None or caption_limit > 0:
            caption_summary = caption_indexed_thumbnails(limit=caption_limit)
        else:
            caption_summary = {
                "captioned_now": 0,
                "tagged_now": 0,
                "skipped": 0,
                "caption_failures": 0,
                "caption_limit": 0,
                "caption_limit_reached": True,
            }

    kept_rows = []
    if keep:
        from thumbnail_search.store import fetch_videos

        kept_rows = list(fetch_videos([video["video_id"] for video in keep]).values())
    type_report = thin_curiosity_report(kept_rows, key_available=vision_available())

    from thumbnail_search.store import finalize_writes, refresh_table

    maintenance = None
    storage_error = None
    try:
        if table_exists():
            maintenance = finalize_writes(compact=True)
            refresh_table()
    except StorageConfigError as exc:
        storage_error = str(exc)

    added = int(indexed.get("indexed_now", 0) or 0)
    skipped_favorites = [
        {"entry": item.get("entry"), "reason": item.get("reason")}
        for item in (favorites.get("unresolved") or [])
    ]
    remaining_uncaptioned_new = 0
    if caption_new_only:
        captioned = 0
        remaining_uncaptioned_new = (
            count_unfinished_captions(newly_indexed_ids) if newly_indexed_ids else 0
        )
        remaining = len(deferred_by_limit) + len(deferred_for_time_ids)
        remaining_kind = "new uploads"
        action = "add-new"
        result_summary = _add_result_summary(added, remaining)
    else:
        captioned = int((caption_summary or {}).get("captioned_now") or 0)
        remaining = count_unfinished_captions()
        remaining_kind = "uncaptioned thumbnails"
        action = "update-rss"
        result_summary = _result_summary("Update thumbnails", added, captioned, remaining, remaining_kind)
    if skipped_favorites:
        skipped_names = ", ".join(item["entry"] for item in skipped_favorites if item.get("entry"))
        result_summary = f"{result_summary}; skipped favorites: {skipped_names}"

    summary = stats()
    summary.update(
        {
            "action": action,
            "checked_channels": len(tracked),
            "favorite_channels": favorites,
            "skipped_favorites": skipped_favorites,
            "registry_channels": {
                "entries": len(registry.get("entries") or []),
                "tracked": len(registry_ids),
                "keep_all": len(registry.get("keep_all_ids") or []),
                "outlier_path": len(registry.get("outlier_ids") or []),
                "by_tier": {
                    tier: len(ids) for tier, ids in (registry.get("by_tier") or {}).items()
                },
                "unresolved": len(registry.get("unresolved") or []),
                "unresolved_channels": registry.get("unresolved") or [],
            },
            "favorite_uploads_kept": len(favorite_new),
            "keep_all_uploads_kept": len(favorite_new),
            "queued_for_settle": len(newly_queued),
            "waiting_for_views": len(waiting),
            "kept_after_cutoff": len(keep),
            "rejected_below_cutoff": len(rejected),
            "outlier_cutoff": OUTLIER_CUTOFF,
            "view_settle_days": VIEW_SETTLE_DAYS,
            "indexed_now": added,
            "added": added,
            "captioned": captioned,
            "remaining": remaining,
            "remaining_kind": remaining_kind,
            "remaining_uncaptioned_new": remaining_uncaptioned_new,
            "deferred_by_limit": len(deferred_by_limit),
            "deferred_for_time": len(deferred_for_time_ids),
            "stopped_for_time": bool(indexed.get("stopped_for_time") or (caption_summary or {}).get("stopped_for_time")),
            "run_limit": limit,
            "caption_new_only": caption_new_only,
            "newly_indexed": len(newly_indexed_ids),
            "captioning": caption_summary,
            "curiosity_balance": type_report,
            "feed_errors": feed_errors,
            "skipped_non_english": skipped_non_english,
            "maintenance": maintenance,
            "storage_error": storage_error,
            "result_summary": result_summary,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    if storage_error:
        raise StorageConfigError(storage_error)
    return summary


def add_new_thumbnails(channel_ids: list[str] | None = None, limit: int = ADD_THUMBNAILS_LIMIT) -> dict[str, Any]:
    """Find and index new uploads without captioning them.

    Newly indexed rows stay uncaptioned (empty caption and tags). Captioning is
    left to caption-uncaptioned / caption-previous. Does not change the
    pending-upload queue used for view settle.
    """
    return update_from_rss(channel_ids=channel_ids, limit=limit, caption_new_only=True)


def run_rss_loop(interval_hours: float = RSS_INTERVAL_HOURS, limit: int | None = None) -> None:
    while True:
        summary = update_from_rss(limit=limit)
        print(json.dumps(summary, indent=2))
        time.sleep(max(interval_hours, 0.1) * 3600)
