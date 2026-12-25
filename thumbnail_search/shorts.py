from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

SHORTS_URL = "https://www.youtube.com/shorts/{video_id}"
_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_REDIRECTS = {301, 302, 303, 307, 308}


def shorts_url(video_id: str) -> str:
    return SHORTS_URL.format(video_id=video_id)


def normalize_is_short(value: Any) -> bool | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if type(value).__name__ in {"bool_", "bool"}:
        return bool(value)
    if value in (0, 1):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "on"}:
        return True
    if text in {"false", "0", "no", "off"}:
        return False
    return None


def parse_is_short_flag(value: Any) -> bool | None:
    """Return True, False, or None for All. Raise ValueError for invalid input."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "on"}:
        return True
    if text in {"false", "0", "no", "off"}:
        return False
    raise ValueError("is_short must be true or false")


def _watch_id(url: str) -> str | None:
    parsed = urlparse(url)
    if parsed.path.rstrip("/") != "/watch":
        return None
    values = parse_qs(parsed.query).get("v") or []
    return values[0] if values else None


def classify_shorts_response(video_id: str, status_code: int, location: str | None, final_url: str) -> bool | None:
    """Decide from the Shorts URL response. Duration is not used."""
    path = urlparse(final_url).path.rstrip("/")
    if status_code == 200 and path == f"/shorts/{video_id}":
        return True
    target = location or final_url
    if status_code in _REDIRECTS or path == "/watch":
        watch_id = _watch_id(target) or _watch_id(final_url)
        if watch_id == video_id or (watch_id is None and "/watch" in (target or "")):
            return False
        if watch_id and watch_id != video_id:
            return False
    return None


def resolve_is_short(video_id: str, *, client: httpx.Client | None = None, timeout: float = 15.0) -> bool | None:
    """Return True if the Shorts URL resolves as a Short, False if it does not, else None."""
    video_id = (video_id or "").strip()
    if not video_id:
        return None
    url = shorts_url(video_id)
    headers = {"User-Agent": _USER_AGENT, "Accept-Language": "en-US,en;q=0.9"}
    owns_client = client is None
    try:
        http = client or httpx.Client(follow_redirects=False, timeout=timeout, headers=headers)
        try:
            response = http.get(url, follow_redirects=False, headers=headers)
        finally:
            if owns_client:
                http.close()
    except Exception:
        return None
    location = response.headers.get("location")
    return classify_shorts_response(video_id, response.status_code, location, str(response.url))


def fill_is_short_flags(
    videos: list[dict[str, Any]],
    *,
    resolver=None,
) -> list[dict[str, Any]]:
    """Set is_short on videos that do not already have a known flag."""
    check = resolver or resolve_is_short
    for video in videos:
        known = normalize_is_short(video.get("is_short"))
        if known is None:
            video["is_short"] = check(video["video_id"])
        else:
            video["is_short"] = known
    return videos


def backfill_is_short(*, force: bool = False, resolver=resolve_is_short) -> dict[str, Any]:
    """Fill is_short on existing rows. Adds the column if needed. Does not rebuild indexes."""
    from thumbnail_search.store import (
        ensure_is_short_column,
        open_table,
        refresh_table,
        table_exists,
        update_is_short_flags,
    )

    if not table_exists():
        raise RuntimeError("Index is not built yet")
    table = open_table()
    added_column = ensure_is_short_column(table)
    table = open_table()
    rows = table.search().select(["video_id", "is_short"]).limit(table.count_rows()).to_list()
    updates: dict[str, bool | None] = {}
    skipped = 0
    unknown = 0
    for row in rows:
        current = normalize_is_short(row.get("is_short"))
        if current is not None and not force:
            skipped += 1
            continue
        flag = resolver(row["video_id"])
        if flag is None:
            unknown += 1
            if current is None:
                continue
        updates[row["video_id"]] = flag
    if updates:
        update_is_short_flags(updates)
        refresh_table()
    table = open_table()
    return {
        "checked": len(rows),
        "updated": len(updates),
        "skipped": skipped,
        "unknown": unknown,
        "added_column": added_column,
        "rebuilt_index": False,
        "table_version": int(table.version),
        "thumbnails": table.count_rows(),
    }
