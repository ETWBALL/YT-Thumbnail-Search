from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from thumbnail_search.config import DATA_DIR, ROOT, ensure_data_dirs
from thumbnail_search.handles import (
    CHANNEL_ID_RE,
    channel_id_from_url,
    fetch_channel_url,
    handle_from_url,
    normalize_handle,
)

FAVORITES_PATH = ROOT / "favorites.txt"
FAVORITES_CACHE_PATH = DATA_DIR / "favorites_cache.json"
HEADERS = {"User-Agent": "Mozilla/5.0"}


def parse_favorites(path: Path = FAVORITES_PATH) -> list[str]:
    if not path.exists():
        return []
    entries: list[str] = []
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        entries.append(line)
    return entries


def load_resolution_cache(path: Path = FAVORITES_CACHE_PATH) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text())
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def save_resolution_cache(cache: dict[str, Any], path: Path = FAVORITES_CACHE_PATH) -> None:
    ensure_data_dirs()
    path.write_text(json.dumps(cache, indent=2, sort_keys=True) + "\n")


def _channel_from_url(url: str) -> dict[str, Any]:
    return fetch_channel_url(url)


def search_channel_candidates(query: str) -> list[dict[str, str]]:
    response = httpx.get(
        "https://www.youtube.com/results",
        params={"search_query": query, "sp": "EgIQAg=="},
        headers=HEADERS,
        follow_redirects=True,
        timeout=20.0,
    )
    response.raise_for_status()
    match = re.search(r"var ytInitialData = (\{.*?\});</script>", response.text)
    if not match:
        return []
    data = json.loads(match.group(1))
    found: list[dict[str, str]] = []

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            renderer = obj.get("channelRenderer")
            if isinstance(renderer, dict) and renderer.get("channelId"):
                title = ((renderer.get("title") or {}).get("simpleText")) or ""
                found.append({"channel_id": renderer["channelId"], "title": title})
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for value in obj:
                walk(value)

    walk(data)
    return found


def _resolved(
    entry: str,
    channel_id: str,
    title: str | None,
    handle: str | None,
    reason: str,
) -> dict[str, Any]:
    return {
        "entry": entry,
        "channel_id": channel_id,
        "title": title,
        "handle": normalize_handle(handle),
        "status": "resolved",
        "uncertain": False,
        "reason": reason,
    }


def _unresolved(entry: str, reason: str, title: str | None = None) -> dict[str, Any]:
    return {
        "entry": entry,
        "channel_id": None,
        "title": title,
        "handle": None,
        "status": "unresolved",
        "uncertain": True,
        "reason": reason,
    }


def _is_youtube_url(text: str) -> bool:
    parsed = urlparse(text if "://" in text else "")
    return parsed.netloc.endswith("youtube.com") or parsed.netloc.endswith("youtu.be")


def _page_matches(page: dict[str, Any], channel_id: str) -> bool:
    page_id = page.get("channel_id")
    return not page_id or page_id == channel_id


def resolve_entry(
    entry: str,
    *,
    fetch_url: Callable[[str], dict[str, Any]] | None = None,
    search: Callable[[str], list[dict[str, str]]] | None = None,
) -> dict[str, Any]:
    """Resolve one favorites line to a channel ID.

    Handles, channel URLs, and channel IDs are used directly. A display name is
    resolved only when exactly one channel has that exact title. Ambiguous names
    are skipped. A display name is never rewritten into a guessed ``@handle``.
    """
    fetch_url = fetch_url or _channel_from_url
    search = search or search_channel_candidates
    text = entry.strip()

    if CHANNEL_ID_RE.fullmatch(text):
        page = fetch_url(f"https://www.youtube.com/channel/{text}")
        handle = page.get("handle") if _page_matches(page, text) else None
        title = page.get("title") if _page_matches(page, text) else None
        return _resolved(entry, text, title, handle, "exact channel id")

    if _is_youtube_url(text):
        hinted_id = channel_id_from_url(text)
        hinted_handle = handle_from_url(text)
        page = fetch_url(text)
        channel_id = page.get("channel_id") or hinted_id
        if not channel_id:
            return _unresolved(entry, page.get("reason") or "link did not resolve", page.get("title"))
        handle = normalize_handle(page.get("handle")) or hinted_handle
        return _resolved(entry, channel_id, page.get("title"), handle, "channel link")

    if text.startswith("@"):
        requested = normalize_handle(text)
        if not requested:
            return _unresolved(entry, "invalid handle")
        page = fetch_url(f"https://www.youtube.com/{requested}")
        if not page.get("channel_id"):
            return _unresolved(entry, page.get("reason") or "handle did not resolve", page.get("title"))
        handle = normalize_handle(page.get("handle")) or requested
        return _resolved(entry, page["channel_id"], page.get("title"), handle, "exact handle")

    # Display name. Do not invent a handle by stripping spaces or punctuation.
    candidates = search(text)
    exact = [item for item in candidates if (item.get("title") or "").strip().lower() == text.lower()]
    unique_ids = {item["channel_id"] for item in exact if item.get("channel_id")}
    if len(unique_ids) > 1:
        return _unresolved(entry, "ambiguous: multiple channels share this exact name")
    if len(unique_ids) != 1:
        return _unresolved(entry, "no exact channel title or handle match")
    chosen = next(item for item in exact if item.get("channel_id") in unique_ids)
    channel_id = chosen["channel_id"]
    if not CHANNEL_ID_RE.fullmatch(channel_id):
        return _unresolved(entry, "no exact channel title or handle match")
    page = fetch_url(f"https://www.youtube.com/channel/{channel_id}")
    handle = None
    title = chosen.get("title")
    if _page_matches(page, channel_id):
        handle = page.get("handle")
        title = page.get("title") or title
    return _resolved(entry, channel_id, title, handle, "exact channel title match")


def _cache_hit(cached: Any) -> bool:
    return (
        isinstance(cached, dict)
        and bool(cached.get("channel_id"))
        and cached.get("status") == "resolved"
        and "handle" in cached
    )


def resolve_favorites(
    path: Path = FAVORITES_PATH,
    cache_path: Path = FAVORITES_CACHE_PATH,
    *,
    fetch_url: Callable[[str], dict[str, Any]] | None = None,
    search: Callable[[str], list[dict[str, str]]] | None = None,
) -> dict[str, Any]:
    cache = load_resolution_cache(cache_path)
    resolved: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    for entry in parse_favorites(path):
        cached = cache.get(entry)
        if _cache_hit(cached):
            resolved.append(cached)
            continue
        result = resolve_entry(entry, fetch_url=fetch_url, search=search)
        cache[entry] = result
        if result.get("status") == "resolved" and result.get("channel_id"):
            resolved.append(result)
        else:
            unresolved.append(result)
    save_resolution_cache(cache, cache_path)
    return {
        "resolved": resolved,
        "unresolved": unresolved,
        "channel_ids": [item["channel_id"] for item in resolved if item.get("channel_id")],
    }


def handles_from_resolved(resolved: list[dict[str, Any]] | None) -> dict[str, str]:
    """Map channel ID to @handle for favorites that resolved with a handle."""
    found: dict[str, str] = {}
    for item in resolved or []:
        handle = normalize_handle(item.get("handle"))
        channel_id = item.get("channel_id")
        if channel_id and handle:
            found[str(channel_id)] = handle
    return found
