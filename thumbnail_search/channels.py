from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any, Callable, Iterable

from thumbnail_search.config import DATA_DIR, ROOT
from thumbnail_search.favorites import (
    load_resolution_cache,
    resolve_entry,
    save_resolution_cache,
)
from thumbnail_search.handles import CHANNEL_ID_RE

CHANNELS_CSV_PATH = ROOT / "channels.csv"
CHANNELS_CACHE_PATH = DATA_DIR / "channels_cache.json"

TIER1 = "tier1"
TIER2 = "tier2"
TIER3 = "tier3"
NICHE = "niche"
TIERS = (TIER1, TIER2, TIER3, NICHE)

# Tier 1 (big shots) and niche favorites keep every upload, like favorites.txt.
# Tier 2 (outlier engines) and Tier 3 (breakout scouts) go through the
# pending/settle/outlier-cutoff path in rss.update_from_rss.
KEEP_ALL_TIERS = frozenset({TIER1, NICHE})
OUTLIER_TIERS = frozenset({TIER2, TIER3})


def normalize_tier(value: str | None) -> str:
    """Map a channels.csv tier label to its slug (tier1/tier2/tier3/niche)."""
    text = (value or "").strip().lower()
    if text in TIERS:
        return text
    if text.startswith("tier 1") or text.startswith("tier1"):
        return TIER1
    if text.startswith("tier 2") or text.startswith("tier2"):
        return TIER2
    if text.startswith("tier 3") or text.startswith("tier3"):
        return TIER3
    if text.startswith("niche"):
        return NICHE
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def parse_channels(path: Path = CHANNELS_CSV_PATH) -> list[dict[str, str]]:
    """Read the channel registry. Rows without a channel_id are kept so the
    resolver can fill them in from the handle or channel name."""
    if not path.exists():
        return []
    entries: list[dict[str, str]] = []
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            name = (row.get("channel_name") or "").strip()
            if not name or name.startswith("#"):
                continue
            channel_id = (row.get("channel_id") or "").strip()
            entries.append(
                {
                    "tier": normalize_tier(row.get("tier")),
                    "channel_name": name,
                    "handle": (row.get("handle") or "").strip(),
                    "channel_id": channel_id if CHANNEL_ID_RE.match(channel_id) else "",
                    "category": (row.get("category") or "").strip(),
                }
            )
    return entries


def empty_registry() -> dict[str, Any]:
    return {
        "entries": [],
        "unresolved": [],
        "channel_ids": [],
        "by_tier": {tier: [] for tier in TIERS},
        "keep_all_ids": [],
        "outlier_ids": [],
    }


def resolve_channels(
    path: Path = CHANNELS_CSV_PATH,
    cache_path: Path = CHANNELS_CACHE_PATH,
    *,
    fetch_url: Callable[[str], dict[str, Any]] | None = None,
    search: Callable[[str], list[dict[str, str]]] | None = None,
) -> dict[str, Any]:
    """Resolve registry rows to channel IDs, grouped by tier.

    Most rows already carry a baked-in channel_id. Rows without one fall back
    to the favorites resolver (exact handle, then exact unique title match)
    with a data/ cache, so a hand-added row still works before its ID is
    baked into channels.csv. Unresolved rows are reported, never guessed.
    A channel_id that appears more than once counts once, under its first tier.
    """
    entries = parse_channels(path)
    if not entries:
        return empty_registry()

    cache = load_resolution_cache(cache_path)
    cache_dirty = False
    unresolved: list[dict[str, Any]] = []
    by_tier: dict[str, list[str]] = {tier: [] for tier in TIERS}
    seen_ids: set[str] = set()

    for entry in entries:
        channel_id = entry["channel_id"]
        if not channel_id:
            # Exact handle first; if that page does not resolve, fall back to
            # an exact unique title match on the channel name. Never guessed.
            lookups = list(dict.fromkeys(filter(None, [entry["handle"], entry["channel_name"]])))
            result: dict[str, Any] = {}
            for lookup in lookups:
                cached = cache.get(lookup)
                if isinstance(cached, dict) and cached.get("channel_id") and cached.get("status") == "resolved":
                    result = cached
                    break
                result = resolve_entry(lookup, fetch_url=fetch_url, search=search)
                cache[lookup] = result
                cache_dirty = True
                if result.get("status") == "resolved" and result.get("channel_id"):
                    break
            if result.get("status") == "resolved" and result.get("channel_id"):
                channel_id = str(result["channel_id"])
                entry["channel_id"] = channel_id
            else:
                unresolved.append({**entry, "reason": result.get("reason")})
                continue
        if channel_id in seen_ids:
            continue
        seen_ids.add(channel_id)
        by_tier.setdefault(entry["tier"], []).append(channel_id)

    if cache_dirty:
        save_resolution_cache(cache, cache_path)

    keep_all_ids = [cid for tier in TIERS if tier in KEEP_ALL_TIERS for cid in by_tier.get(tier, [])]
    outlier_ids = [cid for tier in TIERS if tier in OUTLIER_TIERS for cid in by_tier.get(tier, [])]
    return {
        "entries": entries,
        "unresolved": unresolved,
        "channel_ids": keep_all_ids + outlier_ids,
        "by_tier": by_tier,
        "keep_all_ids": keep_all_ids,
        "outlier_ids": outlier_ids,
    }


def merge_tracked_channels(*groups: Iterable[str]) -> list[str]:
    """Union of channel ID groups, first occurrence wins, order preserved."""
    return list(dict.fromkeys(cid for group in groups for cid in group if cid))
