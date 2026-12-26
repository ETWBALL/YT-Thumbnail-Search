from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

BACKFILL_WORKERS = 8
BACKFILL_BATCH_SIZE = 50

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


def format_shorts_summary(summary: dict[str, Any]) -> str:
    return "\n".join(
        [
            f"Checked: {summary['checked']}",
            f"Labeled Shorts: {summary['labeled_shorts']}",
            f"Labeled long-form: {summary['labeled_long_form']}",
            f"Already labeled: {summary['already_labeled']}",
            f"Still unknown: {summary['still_unknown']}",
        ]
    )


_DEFAULT_RESOLVER = resolve_is_short


def _check_video(video_id: str, resolver, client: httpx.Client | None) -> bool | None:
    if resolver is _DEFAULT_RESOLVER:
        flag = resolve_is_short(video_id, client=client)
        if flag is None:
            flag = resolve_is_short(video_id, client=client)
        return flag
    return resolver(video_id)


def backfill_is_short(
    *,
    force: bool = False,
    resolver=resolve_is_short,
    workers: int = BACKFILL_WORKERS,
    batch_size: int = BACKFILL_BATCH_SIZE,
) -> dict[str, Any]:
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

    pending: list[tuple[str, bool | None]] = []
    already_labeled = 0
    for row in rows:
        current = normalize_is_short(row.get("is_short"))
        if current is not None and not force:
            already_labeled += 1
            continue
        pending.append((row["video_id"], current))

    checked = 0
    labeled_shorts = 0
    labeled_long_form = 0
    workers = max(1, workers)
    batch_size = max(1, batch_size)
    headers = {"User-Agent": _USER_AGENT, "Accept-Language": "en-US,en;q=0.9"}
    client = None
    if resolver is _DEFAULT_RESOLVER:
        client = httpx.Client(follow_redirects=False, timeout=15.0, headers=headers)

    try:
        for start in range(0, len(pending), batch_size):
            batch = pending[start : start + batch_size]
            updates: dict[str, bool] = {}
            with ThreadPoolExecutor(max_workers=min(workers, len(batch))) as pool:
                futures = {
                    pool.submit(_check_video, video_id, resolver, client): (video_id, current)
                    for video_id, current in batch
                }
                for future in as_completed(futures):
                    video_id, current = futures[future]
                    flag = future.result()
                    checked += 1
                    if flag is None:
                        continue
                    if current is True and flag is True:
                        continue
                    if current is False and flag is False:
                        continue
                    updates[video_id] = flag
                    if flag:
                        labeled_shorts += 1
                    else:
                        labeled_long_form += 1
            if updates:
                update_is_short_flags(updates)
            print(
                f"Saved Shorts labels for {min(start + len(batch), len(pending))} of {len(pending)} videos checked.",
                flush=True,
            )
    finally:
        if client is not None:
            client.close()

    refresh_table()
    table = open_table()
    stored = table.search().select(["video_id", "is_short"]).limit(table.count_rows()).to_list()
    still_unknown = sum(1 for row in stored if normalize_is_short(row.get("is_short")) is None)
    updated = labeled_shorts + labeled_long_form
    return {
        "checked": checked,
        "labeled_shorts": labeled_shorts,
        "labeled_long_form": labeled_long_form,
        "already_labeled": already_labeled,
        "still_unknown": still_unknown,
        "updated": updated,
        "skipped": already_labeled,
        "unknown": still_unknown,
        "added_column": added_column,
        "rebuilt_index": False,
        "table_version": int(table.version),
        "thumbnails": table.count_rows(),
    }
