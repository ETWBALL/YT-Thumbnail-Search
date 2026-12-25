from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from thumbnail_search.config import DATA_DIR, ROOT, ensure_data_dirs

FAVORITES_PATH = ROOT / "favorites.txt"
FAVORITES_CACHE_PATH = DATA_DIR / "favorites_cache.json"
CHANNEL_ID_RE = re.compile(r"^UC[\w-]{22}$")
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


def _canonical_channel(html: str) -> tuple[str | None, str | None]:
    canon = re.search(r'<link rel="canonical" href="https://www.youtube.com/channel/(UC[\w-]{22})"', html)
    title = re.search(r"<title>([^<]+)</title>", html)
    channel_id = canon.group(1) if canon else None
    page_title = title.group(1).replace(" - YouTube", "").strip() if title else None
    return channel_id, page_title


def _fetch(url: str) -> httpx.Response:
    return httpx.get(url, headers=HEADERS, follow_redirects=True, timeout=20.0)


def _channel_from_url(url: str) -> dict[str, Any]:
    response = _fetch(url)
    if response.status_code >= 400:
        return {"channel_id": None, "title": None, "reason": f"HTTP {response.status_code} for {url}"}
    channel_id, title = _canonical_channel(response.text)
    if not channel_id:
        return {"channel_id": None, "title": title, "reason": f"No channel ID found at {url}"}
    return {"channel_id": channel_id, "title": title, "reason": None}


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


def resolve_entry(
    entry: str,
    *,
    fetch_url: Callable[[str], dict[str, Any]] | None = None,
    search: Callable[[str], list[dict[str, str]]] | None = None,
) -> dict[str, Any]:
    fetch_url = fetch_url or _channel_from_url
    search = search or search_channel_candidates
    text = entry.strip()
    if CHANNEL_ID_RE.match(text):
        return {
            "entry": entry,
            "channel_id": text,
            "title": None,
            "status": "resolved",
            "uncertain": False,
            "reason": "exact channel id",
        }

    parsed = urlparse(text if "://" in text else "")
    if parsed.netloc.endswith("youtube.com") or parsed.netloc.endswith("youtu.be"):
        result = fetch_url(text)
        if result.get("channel_id"):
            return {
                "entry": entry,
                "channel_id": result["channel_id"],
                "title": result.get("title"),
                "status": "resolved",
                "uncertain": False,
                "reason": "channel link",
            }
        return {
            "entry": entry,
            "channel_id": None,
            "title": result.get("title"),
            "status": "unresolved",
            "uncertain": True,
            "reason": result.get("reason") or "link did not resolve",
        }

    handle = text[1:] if text.startswith("@") else re.sub(r"[^A-Za-z0-9._-]", "", text)
    if handle:
        result = fetch_url(f"https://www.youtube.com/@{handle}")
        title = (result.get("title") or "").strip()
        if result.get("channel_id") and (text.startswith("@") or title.lower() == text.lower()):
            return {
                "entry": entry,
                "channel_id": result["channel_id"],
                "title": result.get("title"),
                "status": "resolved",
                "uncertain": False,
                "reason": "exact handle",
            }

    candidates = search(text)
    exact = [item for item in candidates if item.get("title", "").strip().lower() == text.lower()]
    unique_ids = {item["channel_id"] for item in exact}
    if len(unique_ids) == 1:
        chosen = exact[0]
        return {
            "entry": entry,
            "channel_id": chosen["channel_id"],
            "title": chosen.get("title"),
            "status": "resolved",
            "uncertain": False,
            "reason": "exact channel title match",
        }
    if len(unique_ids) > 1:
        return {
            "entry": entry,
            "channel_id": None,
            "title": None,
            "status": "unresolved",
            "uncertain": True,
            "reason": "ambiguous: multiple channels share this exact name",
        }
    return {
        "entry": entry,
        "channel_id": None,
        "title": None,
        "status": "unresolved",
        "uncertain": True,
        "reason": "no exact channel title or handle match",
    }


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
        if isinstance(cached, dict) and cached.get("channel_id") and cached.get("status") == "resolved":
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
