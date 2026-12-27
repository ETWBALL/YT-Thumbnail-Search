from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Iterable

from thumbnail_search import config
from thumbnail_search.config import ensure_data_dirs
from thumbnail_search.favorites import parse_favorites, resolve_favorites
from thumbnail_search.handles import handle_key
from thumbnail_search.language import (
    detect_channel_language,
    detect_row_language,
    favorite_handle_keys,
    is_english_channel,
    is_english_language,
    is_explicit_english,
    is_favorite_channel,
)
from thumbnail_search.store import (
    delete_video_ids,
    open_table,
    refresh_table,
    stats,
    table_exists,
)


def _channel_label(rows: list[dict[str, Any]], channel_id: str) -> str:
    for row in rows:
        name = (row.get("channel") or "").strip()
        if name:
            return name
    return channel_id


def load_favorite_sets(
    *,
    favorite_ids: set[str] | None = None,
    favorite_names: set[str] | None = None,
    favorite_handles: set[str] | None = None,
    resolve: bool = True,
) -> tuple[set[str], set[str]]:
    """Return favorite channel IDs and handle keys.

    Display names are not identifiers. ``favorite_names`` only contributes
    values that are already ``@handles`` or handle URLs.
    """
    handles = set(favorite_handles or ()) | favorite_handle_keys(parse_favorites())
    for value in favorite_names or ():
        key = handle_key(value)
        if key:
            handles.add(key)
    ids = set(favorite_ids or ())
    if resolve and not favorite_ids:
        resolved = resolve_favorites()
        ids |= {channel_id for channel_id in resolved.get("channel_ids") or [] if channel_id}
        for item in resolved.get("resolved") or []:
            key = handle_key(item.get("handle"))
            if key:
                handles.add(key)
    return ids, handles


def classify_non_english_index(
    rows: list[dict[str, Any]],
    *,
    favorite_ids: set[str] | None = None,
    favorite_names: set[str] | None = None,
    favorite_handles: set[str] | None = None,
) -> dict[str, Any]:
    """Identify non-English channels/videos while preserving every favorite channel."""
    handles = set(favorite_handles or ())
    for value in favorite_names or ():
        key = handle_key(value)
        if key:
            handles.add(key)
    by_channel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        channel_id = row.get("channel_id")
        if not channel_id:
            continue
        by_channel[channel_id].append(row)

    favorite_channel_ids: set[str] = set()
    non_english_channel_ids: set[str] = set()
    delete_video_id_set: set[str] = set()
    preserved_favorite_uploads = 0
    channel_samples: list[dict[str, str]] = []

    for channel_id, channel_rows in by_channel.items():
        channel_name = _channel_label(channel_rows, channel_id)
        channel_handle = next(
            (row.get("channel_handle") for row in channel_rows if row.get("channel_handle")),
            None,
        )
        if is_favorite_channel(
            channel_id=channel_id,
            channel_name=channel_name,
            channel_handle=channel_handle,
            favorite_ids=favorite_ids,
            favorite_handles=handles,
        ):
            favorite_channel_ids.add(channel_id)
            preserved_favorite_uploads += len(channel_rows)
            continue

        channel_lang = detect_channel_language(channel_rows)
        channel_is_english = is_english_channel(channel_rows, default_when_unknown=True)
        if not channel_is_english:
            non_english_channel_ids.add(channel_id)
            delete_video_id_set.update(row["video_id"] for row in channel_rows if row.get("video_id"))
            channel_samples.append(
                {
                    "channel_id": channel_id,
                    "channel": channel_name,
                    "language": channel_lang or "detected-non-en",
                    "thumbnails": str(len(channel_rows)),
                }
            )
            continue

        for row in channel_rows:
            video_id = row.get("video_id")
            if not video_id:
                continue
            explicit = is_explicit_english(row.get("language"))
            if explicit is False:
                delete_video_id_set.add(video_id)
                continue
            code = detect_row_language(row, channel_language=channel_lang or "en")
            if code and not is_english_language(code):
                delete_video_id_set.add(video_id)

    remaining = [row for row in rows if row.get("video_id") not in delete_video_id_set]
    remaining_channels = {row["channel_id"] for row in remaining if row.get("channel_id")}
    return {
        "favorite_channels": len(favorite_channel_ids),
        "favorite_channel_ids": sorted(favorite_channel_ids),
        "favorite_uploads_preserved": preserved_favorite_uploads,
        "non_english_channels": len(non_english_channel_ids),
        "non_english_channel_ids": sorted(non_english_channel_ids),
        "non_english_channel_samples": channel_samples[:20],
        "thumbnails_to_delete": len(delete_video_id_set),
        "video_ids_to_delete": sorted(delete_video_id_set),
        "thumbnails_remaining": len(remaining),
        "channels_remaining": len(remaining_channels),
        "remaining_channel_ids": sorted(remaining_channels),
    }


def _write_tracked_channels(channel_ids: Iterable[str]) -> None:
    ensure_data_dirs()
    config.CHANNELS_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.CHANNELS_PATH.write_text(
        json.dumps(
            {
                "channel_ids": sorted(set(channel_ids)),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def format_prune_summary(summary: dict[str, Any]) -> str:
    samples = summary.get("non_english_channel_samples") or []
    sample_names = ", ".join(
        f"{item.get('channel') or item.get('channel_id')} ({item.get('language')})"
        for item in samples[:8]
    )
    mode = "dry-run" if summary.get("dry_run") else "live"
    lines = [
        f"Prune non-English ({mode})",
        f"Channels removed: {summary.get('non_english_channels', 0)}"
        + (f" — {sample_names}" if sample_names else ""),
        f"Thumbnails deleted: {summary.get('thumbnails_deleted', summary.get('thumbnails_to_delete', 0))}",
        f"Favorite channels preserved: {summary.get('favorite_channels', 0)}",
        f"Favorite uploads preserved: {summary.get('favorite_uploads_preserved', 0)}",
        f"Thumbnails remaining: {summary.get('thumbnails_remaining', 0)}",
        f"Channels remaining: {summary.get('channels_remaining', 0)}",
    ]
    return "\n".join(lines)


def prune_non_english(
    *,
    dry_run: bool = True,
    favorite_ids: set[str] | None = None,
    favorite_names: set[str] | None = None,
    favorite_handles: set[str] | None = None,
    resolve_favorites_network: bool = True,
) -> dict[str, Any]:
    """Remove non-English channels/thumbnails from the index.

    Favorite channels from favorites.txt are always kept, including every upload.
    A favorite is identified by channel ID or @handle, not by display name.
    """
    if not table_exists():
        raise RuntimeError("Index is not built yet")

    fav_ids, fav_handles = load_favorite_sets(
        favorite_ids=favorite_ids,
        favorite_names=favorite_names,
        favorite_handles=favorite_handles,
        resolve=resolve_favorites_network and favorite_ids is None,
    )

    table = open_table()
    columns = ["video_id", "title", "channel", "channel_id", "language", "ocr_text"]
    if "channel_handle" in {field.name for field in table.schema}:
        columns.append("channel_handle")
    rows = (
        table.search()
        .select(columns)
        .limit(table.count_rows())
        .to_list()
    )
    plan = classify_non_english_index(
        rows,
        favorite_ids=fav_ids,
        favorite_handles=fav_handles,
    )
    deleted = 0
    if not dry_run and plan["video_ids_to_delete"]:
        deleted = delete_video_ids(plan["video_ids_to_delete"])
        _write_tracked_channels(plan["remaining_channel_ids"])
        refresh_table()

    index_stats = stats() if table_exists() else {"thumbnails": 0, "channels": 0}
    summary = {
        "action": "prune-non-english",
        "dry_run": dry_run,
        "favorite_channels": plan["favorite_channels"],
        "favorite_channel_ids": plan["favorite_channel_ids"],
        "favorite_uploads_preserved": plan["favorite_uploads_preserved"],
        "non_english_channels": plan["non_english_channels"],
        "non_english_channel_ids": plan["non_english_channel_ids"],
        "non_english_channel_samples": plan["non_english_channel_samples"],
        "thumbnails_to_delete": plan["thumbnails_to_delete"],
        "thumbnails_deleted": 0 if dry_run else deleted,
        "thumbnails_remaining": plan["thumbnails_remaining"] if dry_run else index_stats.get("thumbnails", 0),
        "channels_remaining": plan["channels_remaining"] if dry_run else index_stats.get("channels", 0),
        "tracked_channels_updated": (not dry_run),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    summary["result_summary"] = format_prune_summary(summary)
    return summary
