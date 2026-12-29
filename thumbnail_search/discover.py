from __future__ import annotations

import csv
import logging
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from thumbnail_search.channels import CHANNELS_CSV_PATH, TIER3, parse_channels
from thumbnail_search.config import DISCOVER_COUNT, DISCOVER_MIN_SUBSCRIBERS
from thumbnail_search.handles import CHANNEL_ID_RE, handle_key, normalize_handle
from thumbnail_search.language import non_latin_script_language

logger = logging.getLogger(__name__)

SearchFn = Callable[[str, int], list[dict[str, Any]]]

# Generic discovery queries per registry category. Category-major round-robin
# (see build_queries) so a run that stops early still spans every category
# instead of exhausting one. Deliberately general: categories come from
# channels.csv, nothing is tuned to a specific video or niche.
QUERY_TEMPLATES = (
    "{category} explained",
    "best {category} channels",
    "{category} documentary",
    "how {category} works",
    "{category} for beginners",
    "top {category} creators",
    "{category} deep dive",
    "{category} tutorial",
    "{category} analysis",
    "{category} stories",
)


def registry_categories(entries: list[dict[str, str]]) -> list[str]:
    counts = Counter(entry["category"] for entry in entries if entry.get("category"))
    return [category for category, _ in counts.most_common()]


def build_queries(categories: list[str]) -> list[tuple[str, str]]:
    """(category, query) pairs, round-robin across categories per template."""
    return [
        (category, template.format(category=category))
        for template in QUERY_TEMPLATES
        for category in categories
    ]


def search_youtube(query: str, results: int = 50) -> list[dict[str, Any]]:
    """Flat ytsearch via yt-dlp. Only IDs yt-dlp returns are ever used."""
    import yt_dlp  # lazy: only backfill/discovery need it

    options = {
        "extract_flat": "in_playlist",
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": 30,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(f"ytsearch{results}:{query}", download=False) or {}
    return [entry for entry in (info.get("entries") or []) if entry]


def _candidate_from_entry(entry: dict[str, Any], category: str) -> dict[str, Any] | None:
    channel_id = entry.get("channel_id") or ""
    if not CHANNEL_ID_RE.match(str(channel_id)):
        return None
    name = (entry.get("channel") or entry.get("uploader") or "").strip()
    if not name:
        return None
    handle = normalize_handle(entry.get("uploader_id")) or normalize_handle(entry.get("channel_url"))
    return {
        "channel_id": str(channel_id),
        "channel_name": name,
        "handle": handle or "",
        "category": category,
        "subscriber_count": entry.get("channel_follower_count"),
        "sample_titles": [entry.get("title") or ""],
        "appearances": 1,
    }


def _englishish(candidate: dict[str, Any]) -> bool:
    text = " ".join([candidate["channel_name"], *candidate["sample_titles"]])
    return non_latin_script_language(text) is None


def discover_channels(
    count: int = DISCOVER_COUNT,
    min_subscribers: int = DISCOVER_MIN_SUBSCRIBERS,
    *,
    search: SearchFn | None = None,
    path: Path = CHANNELS_CSV_PATH,
    results_per_query: int = 50,
) -> dict[str, Any]:
    """Find up to ``count`` new channels and append them to channels.csv as tier3.

    Candidates come only from yt-dlp search results (never invented IDs).
    Filtered out: channels already in the registry (by ID or handle),
    non-Latin-script names/titles, and channels whose known subscriber
    count is below ``min_subscribers``. Flat search often omits follower
    counts; unknown counts pass but are reported separately so the
    threshold's real bite is visible in the summary.
    """
    if count < 1:
        raise ValueError("count must be at least 1")
    search = search or search_youtube
    entries = parse_channels(path)
    known_ids = {entry["channel_id"] for entry in entries if entry.get("channel_id")}
    known_handles = {handle_key(entry["handle"]) for entry in entries if entry.get("handle")}
    known_handles.discard(None)

    categories = registry_categories(entries)
    queries = build_queries(categories)

    pool: dict[str, dict[str, Any]] = {}
    rejected_ids: set[str] = set()
    seen_candidates = 0
    already_registered = 0
    below_threshold = 0
    non_english = 0
    search_errors = 0
    queries_run = 0

    def accepted() -> list[dict[str, Any]]:
        return list(pool.values())

    for category, query in queries:
        if len(pool) >= count:
            break
        queries_run += 1
        try:
            results = search(query, results_per_query)
        except Exception as exc:  # one bad query must not kill the run
            search_errors += 1
            logger.warning("discover search failed query=%r error=%s", query, exc)
            continue
        for entry in results:
            candidate = _candidate_from_entry(entry, category)
            if candidate is None:
                continue
            seen_candidates += 1
            channel_id = candidate["channel_id"]
            if channel_id in pool:
                pool[channel_id]["appearances"] += 1
                pool[channel_id]["sample_titles"].extend(candidate["sample_titles"])
                if pool[channel_id]["subscriber_count"] is None:
                    pool[channel_id]["subscriber_count"] = candidate["subscriber_count"]
                continue
            if channel_id in rejected_ids:
                continue
            if channel_id in known_ids or (
                candidate["handle"] and handle_key(candidate["handle"]) in known_handles
            ):
                already_registered += 1
                rejected_ids.add(channel_id)
                continue
            subs = candidate["subscriber_count"]
            if subs is not None and subs < min_subscribers:
                below_threshold += 1
                rejected_ids.add(channel_id)
                continue
            if not _englishish(candidate):
                non_english += 1
                rejected_ids.add(channel_id)
                continue
            pool[channel_id] = candidate

    ranked = sorted(
        accepted(),
        key=lambda c: (
            c["subscriber_count"] is not None,
            c["subscriber_count"] or 0,
            c["appearances"],
        ),
        reverse=True,
    )
    chosen = ranked[:count]
    unknown_subs = sum(1 for c in chosen if c["subscriber_count"] is None)

    if chosen:
        needs_newline = path.exists() and path.stat().st_size > 0 and not path.read_bytes().endswith(b"\n")
        with path.open("a", newline="", encoding="utf-8") as handle:
            if needs_newline:
                handle.write("\n")
            writer = csv.writer(handle)
            for candidate in chosen:
                writer.writerow(
                    [
                        TIER3,
                        candidate["channel_name"],
                        candidate["handle"],
                        candidate["channel_id"],
                        candidate["category"],
                    ]
                )

    summary = {
        "action": "discover-channels",
        "added": len(chosen),
        "requested": count,
        "registry_before": len(entries),
        "registry_after": len(entries) + len(chosen),
        "categories": len(categories),
        "queries_run": queries_run,
        "queries_available": len(queries),
        "candidates_seen": seen_candidates,
        "already_registered": already_registered,
        "below_subscriber_threshold": below_threshold,
        "non_english_filtered": non_english,
        "unknown_subscriber_count": unknown_subs,
        "min_subscribers": min_subscribers,
        "search_errors": search_errors,
        "result_summary": (
            f"Discover channels: added {len(chosen)} of {count} requested "
            f"({queries_run} searches, {already_registered} already registered, "
            f"{below_threshold} below {min_subscribers} subs, "
            f"{unknown_subs} with unknown sub count)"
        ),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    return summary
