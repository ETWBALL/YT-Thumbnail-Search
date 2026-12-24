from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any
from xml.etree import ElementTree

import feedparser
import httpx

from thumbnail_search.config import CHANNELS_PATH, RSS_INTERVAL_HOURS
from thumbnail_search.pipeline import index_videos
from thumbnail_search.store import existing_video_ids, fetch_channel_videos, open_table, stats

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
        return videos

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
    return videos


def update_from_rss(channel_ids: list[str] | None = None) -> dict[str, Any]:
    tracked = channel_ids or load_tracked_channels()
    known = existing_video_ids()
    new_videos: list[dict[str, Any]] = []
    feed_errors: list[dict[str, str]] = []

    for channel_id in tracked:
        try:
            feed_videos = fetch_channel_feed(channel_id)
        except Exception as exc:
            feed_errors.append({"channel_id": channel_id, "error": str(exc)})
            continue
        existing_channel = fetch_channel_videos(channel_id)
        subscriber_count = next(
            (row.get("subscriber_count") for row in existing_channel if row.get("subscriber_count") is not None),
            None,
        )
        language = next((row.get("language") for row in existing_channel if row.get("language")), None)
        category = next((row.get("category") for row in existing_channel if row.get("category")), None)
        for video in feed_videos:
            if video["video_id"] in known:
                continue
            video["subscriber_count"] = subscriber_count
            video["language"] = language
            video["category"] = category
            new_videos.append(video)
            known.add(video["video_id"])

    indexed = {"indexed_now": 0}
    if new_videos:
        # Recompute outliers with the channel videos already stored plus the new uploads.
        channel_context: list[dict[str, Any]] = []
        for channel_id in {video["channel_id"] for video in new_videos}:
            channel_context.extend(fetch_channel_videos(channel_id))
        indexed = index_videos(channel_context + new_videos, overwrite=False)

    summary = stats()
    summary.update(
        {
            "checked_channels": len(tracked),
            "new_videos": len(new_videos),
            "indexed_now": indexed.get("indexed_now", 0),
            "feed_errors": feed_errors,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    return summary


def run_rss_loop(interval_hours: float = RSS_INTERVAL_HOURS) -> None:
    while True:
        summary = update_from_rss()
        print(json.dumps(summary, indent=2))
        time.sleep(max(interval_hours, 0.1) * 3600)
