"""YouTube @handles.

A handle identifies one channel. Display names do not: many channels can share
a name. Handles are resolved from a handle URL or from a channel ID page, never
by guessing a handle from the display name.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from thumbnail_search import config

CHANNEL_ID_RE = re.compile(r"^UC[\w-]{22}$")
HANDLE_BODY_RE = re.compile(r"[A-Za-z0-9._-]{3,30}")
HANDLE_IN_URL_RE = re.compile(
    r"youtube\.com/(@[A-Za-z0-9._-]{3,30})(?:[/?#]|$)",
    re.IGNORECASE,
)
CHANNEL_ID_IN_URL_RE = re.compile(r"youtube\.com/channel/(UC[\w-]{22})", re.IGNORECASE)
VANITY_RE = re.compile(
    r'"vanityChannelUrl":"https?://(?:www\.)?youtube\.com/(@[A-Za-z0-9._-]{3,30})"'
)
OWNER_RE = re.compile(
    r'"ownerUrls":\["https?://(?:www\.)?youtube\.com/(@[A-Za-z0-9._-]{3,30})"'
)
CANONICAL_HANDLE_RE = re.compile(
    r'rel="canonical" href="https://www\.youtube\.com/(@[A-Za-z0-9._-]{3,30})"'
)
CANONICAL_CHANNEL_RE = re.compile(
    r'rel="canonical" href="https://www\.youtube\.com/channel/(UC[\w-]{22})"'
)
EXTERNAL_ID_RE = re.compile(r'"externalId":"(UC[\w-]{22})"')
TITLE_RE = re.compile(r"<title>([^<]+)</title>")
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"}


def normalize_handle(value: Any) -> str | None:
    """Return ``@Handle`` when ``value`` is a handle or a URL that contains one.

    Display names are not handles. A bare word without ``@`` is left alone so a
    shared channel name cannot be treated as an identifier.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if "youtube.com" in text.lower() or "youtu.be" in text.lower():
        return handle_from_url(text)
    if not text.startswith("@"):
        return None
    token = text[1:]
    if not HANDLE_BODY_RE.fullmatch(token) or CHANNEL_ID_RE.fullmatch(token):
        return None
    if not re.search(r"[A-Za-z0-9]", token):
        return None
    return f"@{token}"


def handle_key(value: Any) -> str | None:
    """Lowercase handle without ``@``, for comparisons."""
    handle = normalize_handle(value)
    if not handle:
        return None
    return handle[1:].lower()


def handle_from_url(url: str | None) -> str | None:
    if not url:
        return None
    match = HANDLE_IN_URL_RE.search(str(url).replace("\\/", "/"))
    if not match:
        return None
    return normalize_handle(match.group(1))


def channel_id_from_url(url: str | None) -> str | None:
    if not url:
        return None
    match = CHANNEL_ID_IN_URL_RE.search(str(url).replace("\\/", "/"))
    if not match:
        return None
    return match.group(1)


def parse_channel_page(html: str, final_url: str | None = None) -> dict[str, Any]:
    """Read channel ID, display name, and @handle from a channel page.

    The handle comes from the page's own vanity URL. Other channels recommended
    on the page are ignored, and the display name is never turned into a handle.
    """
    text = (html or "").replace("\\/", "/")
    channel_id = None
    canon = CANONICAL_CHANNEL_RE.search(text)
    if canon:
        channel_id = canon.group(1)
    if not channel_id:
        external = EXTERNAL_ID_RE.search(text)
        if external:
            channel_id = external.group(1)
    title = None
    title_match = TITLE_RE.search(text)
    if title_match:
        title = re.sub(r"\s+-\s+YouTube\s*$", "", title_match.group(1)).strip() or None
    handle = None
    for pattern in (VANITY_RE, OWNER_RE, CANONICAL_HANDLE_RE):
        found = pattern.search(text)
        if found:
            handle = normalize_handle(found.group(1))
            if handle:
                break
    if not handle:
        handle = handle_from_url(final_url)
    return {"channel_id": channel_id, "title": title, "handle": handle}


def _handle_cache_path():
    return config.DATA_DIR / "channel_handles.json"


def read_handle_cache() -> dict[str, str]:
    path = _handle_cache_path()
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    cleaned: dict[str, str] = {}
    for channel_id, handle in payload.items():
        normalized = normalize_handle(handle)
        if CHANNEL_ID_RE.fullmatch(str(channel_id)) and normalized:
            cleaned[str(channel_id)] = normalized
    return cleaned


def remember_channel_handle(channel_id: str, handle: str | None) -> None:
    """Cache a handle learned from a channel ID page. Local data only, not R2."""
    normalized = normalize_handle(handle)
    if not CHANNEL_ID_RE.fullmatch(channel_id or "") or not normalized:
        return
    cache = read_handle_cache()
    if cache.get(channel_id) == normalized:
        return
    cache[channel_id] = normalized
    path = _handle_cache_path()
    try:
        config.ensure_data_dirs()
        path.write_text(json.dumps(cache, indent=2, sort_keys=True) + "\n")
    except OSError:
        return


def fetch_channel_url(url: str) -> dict[str, Any]:
    try:
        response = httpx.get(url, headers=HEADERS, follow_redirects=True, timeout=20.0)
    except httpx.HTTPError:
        return {
            "channel_id": None,
            "title": None,
            "handle": None,
            "reason": f"request failed for {url}",
        }
    if response.status_code >= 400:
        return {
            "channel_id": None,
            "title": None,
            "handle": None,
            "reason": f"HTTP {response.status_code} for {url}",
        }
    parsed = parse_channel_page(response.text, final_url=str(response.url))
    if not parsed.get("channel_id"):
        parsed["reason"] = f"No channel ID found at {url}"
    else:
        parsed["reason"] = None
        remember_channel_handle(parsed["channel_id"], parsed.get("handle"))
    return parsed


def lookup_handle_by_channel_id(channel_id: str) -> str | None:
    """Return the @handle for a channel ID.

    This never searches by display name. An id that is not a YouTube channel
    ID returns ``None`` without a request.
    """
    channel_id = (channel_id or "").strip()
    if not CHANNEL_ID_RE.fullmatch(channel_id):
        return None
    cached = read_handle_cache().get(channel_id)
    if cached:
        return cached
    try:
        page = fetch_channel_url(f"https://www.youtube.com/channel/{channel_id}")
    except Exception:
        return None
    return normalize_handle(page.get("handle"))


def backfill_channel_handles(
    *,
    force: bool = False,
    lookup=None,
) -> dict[str, Any]:
    """Fill ``channel_handle`` on existing rows by channel ID.

    Looks up ``https://www.youtube.com/channel/<id>`` and writes the @handle.
    Does not search by display name, does not delete rows, and does not rebuild
    embeddings, OCR, or captions. Caller must point this at the index they
    intend to update. This function is not run by add-thumbnails.
    """
    from thumbnail_search.store import (
        ensure_channel_handle_column,
        open_table,
        table_exists,
        update_channel_handles,
    )

    resolve = lookup or lookup_handle_by_channel_id
    if not table_exists():
        raise RuntimeError("Index is not built yet")
    table = open_table()
    added_column = ensure_channel_handle_column(table)
    table = open_table()
    rows = (
        table.search()
        .select(["video_id", "channel_id", "channel_handle"])
        .limit(table.count_rows())
        .to_list()
    )

    already = 0
    missing_channel_id = 0
    by_channel: dict[str, list[str]] = {}
    for row in rows:
        current = normalize_handle(row.get("channel_handle"))
        if current and not force:
            already += 1
            continue
        channel_id = (row.get("channel_id") or "").strip()
        if not CHANNEL_ID_RE.fullmatch(channel_id):
            missing_channel_id += 1
            continue
        by_channel.setdefault(channel_id, []).append(row["video_id"])

    unresolved: list[dict[str, str]] = []
    updated_videos = 0
    updated_channels = 0
    for channel_id, video_ids in by_channel.items():
        try:
            handle = normalize_handle(resolve(channel_id))
        except Exception:
            handle = None
        if not handle:
            unresolved.append(
                {
                    "channel_id": channel_id,
                    "reason": "no handle found for this channel id",
                }
            )
            continue
        update_channel_handles({video_id: handle for video_id in video_ids})
        updated_videos += len(video_ids)
        updated_channels += 1

    table = open_table()
    return {
        "checked_channels": len(by_channel),
        "updated_channels": updated_channels,
        "updated_videos": updated_videos,
        "already_had_handle": already,
        "missing_channel_id": missing_channel_id,
        "unresolved": unresolved,
        "added_column": added_column,
        "deleted": 0,
        "rebuilt_index": False,
        "thumbnails": table.count_rows(),
    }


def format_handles_summary(summary: dict[str, Any]) -> str:
    unresolved = summary.get("unresolved") or []
    lines = [
        f"Checked channels: {summary.get('checked_channels', 0)}",
        f"Updated channels: {summary.get('updated_channels', 0)}",
        f"Updated videos: {summary.get('updated_videos', 0)}",
        f"Already had a handle: {summary.get('already_had_handle', 0)}",
        f"Unresolved channel ids: {len(unresolved)}",
    ]
    for item in unresolved:
        lines.append(f"Skipped {item.get('channel_id')}: {item.get('reason')}")
    return "\n".join(lines)
