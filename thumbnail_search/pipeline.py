from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from typing import Any

from tqdm import tqdm

from thumbnail_search.config import (
    CAPTION_BATCH_SIZE,
    CAPTION_WORKERS,
    CAPTION_PREVIOUS_LIMIT,
    CHANNELS_PATH,
    DEFAULT_TARGET,
    INDEX_BATCH_SIZE,
    JOB_SAVE_RESERVE_SECONDS,
    JOB_TIMEOUT_SECONDS,
    KEEP_THUMBNAILS,
    MANIFEST_PATH,
    MIN_VIDEOS_PER_CHANNEL,
    ensure_data_dirs,
)
from thumbnail_search.caption import (
    clear_caption_trace,
    describe_thumbnail,
    log_caption_attempt,
    vision_status,
)
from thumbnail_search.dataset import load_video_metadata, sample_whole_channels
from thumbnail_search.download import download_thumbnails
from thumbnail_search.outlier import compute_outlier_scores
from thumbnail_search.shorts import fill_is_short_flags
from thumbnail_search.store import existing_video_ids, finalize_writes, stats, write_records


def get_embedder():
    """Load the SigLIP embedder only when indexing or search needs it."""
    from thumbnail_search.embed import get_embedder as _get_embedder

    return _get_embedder()


def get_ocr():
    """Load RapidOCR only when indexing needs it."""
    from thumbnail_search.ocr import get_ocr as _get_ocr

    return _get_ocr()


def _write_json(path, payload) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def job_deadline_epoch() -> float | None:
    """Return the epoch time when cloud work must stop so the job can still save.

    GitHub Actions sets THUMBNAIL_JOB_STARTED_AT. Local runs leave it unset and
    keep going until the caption or add cap is reached.
    """
    started = (os.environ.get("THUMBNAIL_JOB_STARTED_AT") or "").strip()
    if not started:
        return None
    timeout = float(os.environ.get("THUMBNAIL_JOB_TIMEOUT_SECONDS") or JOB_TIMEOUT_SECONDS)
    reserve = float(os.environ.get("THUMBNAIL_JOB_SAVE_RESERVE_SECONDS") or JOB_SAVE_RESERVE_SECONDS)
    return float(started) + timeout - reserve


def deadline_reached(deadline: float | None) -> bool:
    return deadline is not None and time.time() >= deadline


def index_videos(
    videos: list[dict[str, Any]],
    overwrite: bool = False,
    deadline: float | None = None,
    *,
    caption: bool = True,
) -> dict[str, Any]:
    """Download, embed, OCR, and write thumbnails.

    When ``caption`` is True (default), and vision is available, each new row is
    captioned and tagged during indexing. Pass ``caption=False`` to leave new
    rows uncaptioned so a later caption job can fill them.
    """
    ensure_data_dirs()
    already = set() if overwrite else existing_video_ids()
    pending = [video for video in videos if video["video_id"] not in already]
    fill_is_short_flags(pending)
    if not pending:
        summary = stats()
        summary["indexed_now"] = 0
        return summary

    outlier_scores = compute_outlier_scores(videos)
    paths = download_thumbnails([video["video_id"] for video in pending])
    embedder = get_embedder()
    ocr = get_ocr()
    caption_status = vision_status()

    indexed = 0
    failed = 0
    caption_failures = 0
    batch: list[dict[str, Any]] = []
    first_write = overwrite or not already
    stopped_for_time = False
    deferred_for_time: list[str] = []

    usable = [video for video in pending if video["video_id"] in paths]
    for start in tqdm(range(0, len(usable), INDEX_BATCH_SIZE), desc="Embedding and OCR"):
        if deadline_reached(deadline):
            stopped_for_time = True
            deferred_for_time.extend(video["video_id"] for video in usable[start:])
            break
        chunk = usable[start : start + INDEX_BATCH_SIZE]
        chunk_paths = [paths[video["video_id"]] for video in chunk]
        try:
            embeddings = embedder.embed_images(chunk_paths)
        except Exception as exc:
            raise RuntimeError(f"Embedding failed: {exc}") from exc

        for offset, (video, embedding, path) in enumerate(zip(chunk, embeddings, chunk_paths)):
            clear_caption_trace()
            if deadline_reached(deadline):
                stopped_for_time = True
                deferred_for_time.extend(item["video_id"] for item in chunk[offset:])
                deferred_for_time.extend(item["video_id"] for item in usable[start + INDEX_BATCH_SIZE :])
                break
            try:
                ocr_text = ocr.read(path)
            except Exception:
                ocr_text = ""
                failed += 1
            caption_text = ""
            labels: list[str] = []
            curiosity_types: list[str] = []
            scroll_stoppers: list[str] = []
            if caption and caption_status.get("available"):
                started = time.perf_counter()
                try:
                    described = describe_thumbnail(path, video_id=video["video_id"])
                    caption_text = described.get("caption") or ""
                    labels = list(described.get("labels") or [])
                    curiosity_types = list(described.get("curiosity_types") or [])
                    scroll_stoppers = list(described.get("scroll_stoppers") or [])
                except Exception as exc:
                    log_caption_attempt(
                        video["video_id"],
                        time.perf_counter() - started,
                        gemini_error=exc,
                    )
                    caption_failures += 1
                else:
                    log_caption_attempt(
                        video["video_id"],
                        time.perf_counter() - started,
                        empty_tags=_caption_returned_without_tags(described),
                    )
            record = {
                **video,
                "ocr_text": ocr_text,
                "caption": caption_text,
                "labels": labels,
                "curiosity_types": curiosity_types,
                "scroll_stoppers": scroll_stoppers,
                "outlier_score": outlier_scores.get(video["video_id"]),
                "embedding": embedding.astype("float32").tolist(),
            }
            batch.append(record)

        if batch:
            write_records(batch, overwrite=first_write)
            first_write = False
            indexed += len(batch)
            if not KEEP_THUMBNAILS:
                written_ids = {record["video_id"] for record in batch}
                for video, path in zip(chunk, chunk_paths):
                    if video["video_id"] not in written_ids:
                        continue
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass
            batch = []
        if stopped_for_time:
            break

    if indexed:
        finalize_writes(compact=False)

    channels = sorted({video["channel_id"] for video in videos})
    _write_json(
        CHANNELS_PATH,
        {
            "channel_ids": channels,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    summary = stats()
    summary.update(
        {
            "indexed_now": indexed,
            "download_failures": len(pending) - len(paths),
            "ocr_failures": failed,
            "caption_failures": caption_failures,
            "vision": caption_status,
            "requested": len(videos),
            "stopped_for_time": stopped_for_time,
            "deferred_for_time": deferred_for_time,
        }
    )
    _write_json(
        MANIFEST_PATH,
        {
            **summary,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    return summary


def build_index(
    target: int = DEFAULT_TARGET,
    min_videos_per_channel: int = MIN_VIDEOS_PER_CHANNEL,
    overwrite: bool = False,
) -> dict[str, Any]:
    videos = load_video_metadata()
    sampled = sample_whole_channels(
        videos,
        target=target,
        min_videos_per_channel=min_videos_per_channel,
    )
    if not sampled:
        raise RuntimeError("Channel sampling produced no videos")
    summary = index_videos(sampled, overwrite=overwrite)
    summary["sampled_videos"] = len(sampled)
    summary["sampled_channels"] = len({video["channel_id"] for video in sampled})
    return summary


CAPTION_ATTEMPT_CAP = 3


def row_needs_caption(row: dict[str, Any]) -> bool:
    """True when an indexed row still needs a caption or tags.

    Poison-row cap: a row with a caption that has failed to produce
    tags CAPTION_ATTEMPT_CAP times is accepted as caption-only done,
    so "caption everything" can actually reach zero remaining.
    """
    already_tagged = bool(row.get("curiosity_types") or row.get("scroll_stoppers"))
    if row.get("caption") and already_tagged:
        return False
    if row.get("caption") and int(row.get("caption_attempts") or 0) >= CAPTION_ATTEMPT_CAP:
        return False
    return True


def _caption_returned_without_tags(described: dict[str, Any]) -> bool:
    """True when Gemini returned a caption but neither tag list has a value.

    This is not a caption failure. The row stays unfinished under `row_needs_caption`.
    """
    caption = str(described.get("caption") or "").strip()
    return bool(caption) and not (described.get("curiosity_types") or described.get("scroll_stoppers"))


UNFINISHED_CLAUSE = (
    "(caption IS NULL OR caption = '' "
    "OR (array_length(curiosity_types) = 0 AND array_length(scroll_stoppers) = 0))"
)


def _caption_rows(
    video_ids: set[str] | None = None,
    *,
    only_unfinished: bool = False,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    from thumbnail_search.store import (
        ensure_caption_attempts_column,
        ensure_search_fields,
        open_table,
        table_exists,
    )

    if not table_exists():
        return []
    ensure_search_fields()
    ensure_caption_attempts_column()
    table = open_table()
    query = table.search().select(
        ["video_id", "caption", "curiosity_types", "scroll_stoppers", "outlier_score", "caption_attempts"]
    )
    clauses = []
    if only_unfinished:
        clauses.append(UNFINISHED_CLAUSE)
    if video_ids is not None:
        ids = ", ".join(
            "'" + str(video_id).replace("'", "''") + "'" for video_id in sorted(video_ids)
        )
        clauses.append(f"video_id IN ({ids})" if ids else "video_id = '__none__'")
    if clauses:
        try:
            query = query.where(" AND ".join(clauses), prefilter=True)
        except Exception:
            query = table.search().select(
                ["video_id", "caption", "curiosity_types", "scroll_stoppers", "outlier_score", "caption_attempts"]
            )
            clauses = []
    rows = query.limit(limit if limit is not None else table.count_rows()).to_list()
    if not clauses:
        if only_unfinished:
            rows = [row for row in rows if row_needs_caption(row)]
        if video_ids is not None:
            allowed = set(video_ids)
            rows = [row for row in rows if row.get("video_id") in allowed]
        if limit is not None:
            rows = rows[:limit]
    return rows


def count_unfinished_captions(video_ids: set[str] | None = None) -> int:
    """Count indexed thumbnails that still need a caption or tags."""
    from thumbnail_search.store import open_table, table_exists

    if video_ids is None and table_exists():
        try:
            return int(open_table().count_rows(filter=UNFINISHED_CLAUSE))
        except Exception:
            pass
    return sum(
        1
        for row in _caption_rows(video_ids, only_unfinished=True)
        if row_needs_caption(row)
    )


def count_captioned_rows(video_ids: set[str] | None = None) -> int:
    """Count indexed thumbnails that already have a caption."""
    return sum(1 for row in _caption_rows(video_ids) if row.get("caption"))


def caption_indexed_thumbnails(
    force: bool = False,
    limit: int | None = None,
    video_ids: set[str] | list[str] | None = None,
    deadline: float | None = None,
    only_unfinished: bool = False,
    shard: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Fill captions, labels, curiosity types, and scroll stoppers on indexed rows.

    Does not rebuild embeddings or OCR. Without a caption provider key the tag fields stay empty.
    Rows that already have captions and tags are skipped, so a stopped run can resume.
    `limit` caps how many unfinished rows this call will try.
    `video_ids` restricts captioning to those indexed rows.
    `deadline` stops starting new captions when the cloud job needs time left to save.
    `only_unfinished` iterates only rows `row_needs_caption` selects. The progress bar
    then skips thumbnails that already have a caption and tags.
    """
    if limit is not None and limit < 1:
        raise ValueError("limit must be at least 1")
    from thumbnail_search.caption import (
        clear_caption_trace,
        describe_thumbnail,
        log_caption_attempt,
        reset_caption_circuit_breaker,
        vision_status,
    )

    reset_caption_circuit_breaker()
    from thumbnail_search.download import download_thumbnail, thumbnail_path
    from thumbnail_search.store import finalize_writes, table_exists, update_captions

    if deadline is None:
        deadline = job_deadline_epoch()
    status = vision_status()
    if not table_exists():
        summary = stats()
        summary.update(
            {
                "captioned_now": 0,
                "tagged_now": 0,
                "skipped": 0,
                "caption_failures": 0,
                "caption_limit": limit,
                "caption_limit_reached": False,
                "stopped_for_time": False,
                "remaining": 0,
                "vision": status,
            }
        )
        return summary

    allowed = None if video_ids is None else set(video_ids)
    # Fetch only the rows this run can attempt when possible: unfinished
    # rows are filtered in LanceDB instead of scanning the whole table.
    fetch_limit = limit if (only_unfinished and not force) else None
    rows = _caption_rows(allowed, only_unfinished=only_unfinished, limit=fetch_limit)
    targets: list[dict[str, Any]] = []
    skipped = 0
    for row in rows:
        if not row_needs_caption(row) and not force:
            skipped += 1
            continue
        if shard is not None:
            import hashlib

            index, total = shard
            bucket = int(hashlib.md5(str(row["video_id"]).encode()).hexdigest(), 16) % total
            if bucket != index:
                continue
        targets.append(row)
    # Highest outliers first: the most useful thumbnails get captions
    # first while a backlog drains.
    targets.sort(key=lambda row: float(row.get("outlier_score") or 0), reverse=True)
    limit_reached = False
    if limit is not None and len(targets) > limit:
        targets = targets[:limit]
        limit_reached = True
    elif limit is not None and len(targets) >= limit and only_unfinished:
        # We fetched at most `limit` unfinished rows; more may remain.
        limit_reached = count_unfinished_captions(allowed) > len(targets)

    updated = 0
    failures = 0
    tagged = 0
    attempted = 0
    stopped_for_time = False
    wrote_any = False
    pending_updates: list[tuple[int, dict[str, Any]]] = []
    batch_size = max(1, int(CAPTION_BATCH_SIZE))
    workers = max(1, int(CAPTION_WORKERS))

    def flush_pending() -> None:
        nonlocal wrote_any
        if not pending_updates:
            return
        ordered = [item for _, item in sorted(pending_updates, key=lambda pair: pair[0])]
        update_captions(ordered)
        pending_updates.clear()
        wrote_any = True

    def caption_one(index: int, row: dict[str, Any], path) -> dict[str, Any]:
        video_id = row["video_id"]
        started = time.perf_counter()
        if path is None:
            log_caption_attempt(video_id, time.perf_counter() - started, download_failed=True)
            return {"index": index, "ok": False}
        if not status.get("available"):
            log_caption_attempt(
                video_id,
                time.perf_counter() - started,
                detail=str(status.get("reason") or "vision unavailable"),
            )
            return {"index": index, "ok": False, "skipped": True}
        # Caption exists but tags are missing: tags-only is far cheaper
        # than re-captioning, and the existing caption is preserved.
        if deadline_reached(deadline):
            return {"index": index, "ok": False, "stopped": True}
        tags_only = bool(row.get("caption")) and not (
            row.get("curiosity_types") or row.get("scroll_stoppers")
        ) and not force
        try:
            described = describe_thumbnail(
                path, video_id=video_id, force=force, tags_only=tags_only
            )
        except TypeError:
            described = describe_thumbnail(path, video_id=video_id, force=force)
        except Exception as exc:
            log_caption_attempt(video_id, time.perf_counter() - started, gemini_error=exc)
            return {"index": index, "ok": False}
        log_caption_attempt(
            video_id,
            time.perf_counter() - started,
            empty_tags=_caption_returned_without_tags(described) and not tags_only,
        )
        return {
            "index": index,
            "ok": True,
            "update": {
                "video_id": video_id,
                "caption": (row.get("caption") or "") if tags_only else (described.get("caption") or ""),
                "labels": list(described.get("labels") or []),
                "curiosity_types": list(described.get("curiosity_types") or []),
                "scroll_stoppers": list(described.get("scroll_stoppers") or []),
            },
        }

    interrupted = False
    try:
        progress = "Captioning uncaptioned thumbnails" if only_unfinished else "Captioning thumbnails"
        # Prefetch downloads in parallel instead of one inline download
        # before each caption call.
        paths: dict[str, Any] = {}
        missing = [
            row["video_id"] for row in targets if not thumbnail_path(row["video_id"]).exists()
        ]
        if missing:
            from thumbnail_search.download import download_thumbnails

            paths.update(download_thumbnails(missing))
        for row in targets:
            video_id = row["video_id"]
            if video_id not in paths:
                candidate = thumbnail_path(video_id)
                paths[video_id] = candidate if candidate.exists() else None

        from concurrent.futures import ThreadPoolExecutor, as_completed

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {}
            for index, row in enumerate(targets):
                if deadline_reached(deadline):
                    stopped_for_time = True
                    break
                attempted += 1
                futures[pool.submit(caption_one, index, row, paths.get(row["video_id"]))] = index
            try:
                for future in tqdm(
                    as_completed(futures), total=len(futures), desc=progress, unit="thumbnail"
                ):
                    result = future.result()
                    if result.get("stopped"):
                        stopped_for_time = True
                        continue
                    if result.get("skipped"):
                        skipped += 1
                        continue
                    if not result.get("ok"):
                        failures += 1
                        continue
                    update = result["update"]
                    pending_updates.append((result["index"], update))
                    updated += 1
                    if update.get("curiosity_types") or update.get("scroll_stoppers"):
                        tagged += 1
                    if len(pending_updates) >= batch_size:
                        flush_pending()
            except KeyboardInterrupt:
                interrupted = True
                for future in futures:
                    future.cancel()
                raise
    except KeyboardInterrupt:
        interrupted = True
        raise
    finally:
        try:
            flush_pending()
            if wrote_any:
                finalize_writes(compact=False)
        except Exception:
            if not interrupted:
                raise
    summary = stats()
    summary.update(
        {
            "captioned_now": updated,
            "tagged_now": tagged,
            "skipped": skipped,
            "caption_failures": failures,
            "caption_limit": limit,
            "caption_limit_reached": limit_reached,
            "stopped_for_time": stopped_for_time,
            "remaining": count_unfinished_captions(allowed),
            "vision": status,
        }
    )
    return summary


def _format_result_summary(action: str, added: int, captioned: int, remaining: int, remaining_label: str) -> str:
    return f"{action}: added {added}, captioned {captioned}, remaining {remaining} {remaining_label}"


def _caption_existing_thumbnails(
    limit: int,
    *,
    only_unfinished: bool,
    action: str,
    action_label: str,
    remaining_label: str,
    until_done: bool = False,
    shard: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Caption indexed thumbnails without adding new ones.

    `only_unfinished` restricts the pass to rows that are not fully captioned.
    Remaining always uses `row_needs_caption`: no caption, or a caption with
    neither curiosity tags nor scroll-stopper tags.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    from thumbnail_search.store import StorageConfigError, finalize_writes, refresh_table, table_exists

    before = stats()
    deadline = job_deadline_epoch()
    caption_kwargs: dict[str, Any] = {"limit": limit, "deadline": deadline, "shard": shard}
    if only_unfinished:
        caption_kwargs["only_unfinished"] = True
    caption_summary = caption_indexed_thumbnails(**caption_kwargs)
    passes = 1
    if until_done:
        # Keep captioning batches until nothing remains, the job
        # deadline approaches, or a pass makes no progress (all
        # providers quota-dead / poison rows only).
        while (
            count_unfinished_captions() > 0
            and not caption_summary.get("stopped_for_time")
            and int(caption_summary.get("captioned_now") or 0) > 0
        ):
            caption_summary = caption_indexed_thumbnails(**caption_kwargs)
            passes += 1
            if passes > 100:
                break
    maintenance = None
    storage_error = None
    try:
        if table_exists():
            maintenance = finalize_writes(compact=True)
            refresh_table()
    except StorageConfigError as exc:
        storage_error = str(exc)

    remaining = count_unfinished_captions()
    added = 0
    captioned = int(caption_summary.get("captioned_now") or 0)
    summary = stats()
    summary.update(
        {
            "action": action,
            "added": added,
            "captioned": captioned,
            "remaining": remaining,
            "remaining_kind": remaining_label,
            "run_limit": limit,
            "until_done": until_done,
            "passes": passes,
            "shard": list(shard) if shard else None,
            "only_unfinished": only_unfinished,
            "stopped_for_time": bool(caption_summary.get("stopped_for_time")),
            "thumbnails_before": before.get("thumbnails", 0),
            "captioning": caption_summary,
            "maintenance": maintenance,
            "storage_error": storage_error,
            "result_summary": _format_result_summary(
                action_label,
                added,
                captioned,
                remaining,
                remaining_label,
            ),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    if storage_error:
        raise StorageConfigError(storage_error)
    return summary


def caption_previous_thumbnails(limit: int = CAPTION_PREVIOUS_LIMIT, until_done: bool = False, shard: tuple[int, int] | None = None) -> dict[str, Any]:
    """Scan every indexed thumbnail and caption rows that still need a caption or tags.

    This pass walks fully captioned rows as well as unfinished ones. A row with a
    caption but neither curiosity tags nor scroll-stopper tags is sent through
    captioning. A row that already has a caption and tags is not rewritten.
    Does not add new thumbnails.
    """
    return _caption_existing_thumbnails(
        limit,
        only_unfinished=False,
        action="caption-previous",
        action_label="Caption previous thumbnails",
        remaining_label="uncaptioned thumbnails",
        until_done=until_done,
        shard=shard,
    )


def caption_uncaptioned_thumbnails(limit: int = CAPTION_PREVIOUS_LIMIT, until_done: bool = False, shard: tuple[int, int] | None = None) -> dict[str, Any]:
    """Caption only indexed thumbnails that are not fully captioned.

    A row is not fully captioned when it has no caption, or when it has a caption
    but neither curiosity tags nor scroll-stopper tags. Rows that already have a
    caption and tags are not scanned and are not sent through captioning.
    Does not add new thumbnails.
    """
    return _caption_existing_thumbnails(
        limit,
        only_unfinished=True,
        action="caption-uncaptioned",
        action_label="Caption uncaptioned thumbnails",
        remaining_label="not-fully-captioned thumbnails",
        until_done=until_done,
        shard=shard,
    )


def tag_indexed_thumbnails(force: bool = False, limit: int | None = None) -> dict[str, Any]:
    """Re-run captioning on thumbnails already indexed."""
    return caption_indexed_thumbnails(force=force, limit=limit)


def redo_reasoning_captions() -> dict[str, Any]:
    """Redo stored captions that are model reasoning text, including cache entries."""
    from thumbnail_search.caption import (
        delete_cached_caption,
        describe_thumbnail,
        is_reasoning_caption,
        list_reasoning_cache_ids,
        log_caption_attempt,
        vision_status,
    )
    from thumbnail_search.download import download_thumbnail, thumbnail_path
    from thumbnail_search.store import finalize_writes, open_table, update_captions

    status = vision_status()
    table = open_table()
    rows = table.search().select(["video_id", "caption"]).limit(table.count_rows()).to_list()
    bad_ids = {row["video_id"] for row in rows if is_reasoning_caption(row.get("caption"))}
    bad_ids.update(list_reasoning_cache_ids())
    redone = 0
    failures = 0
    pending_updates = []
    for video_id in sorted(bad_ids):
        clear_caption_trace()
        started = time.perf_counter()
        delete_cached_caption(video_id)
        if not status.get("available"):
            log_caption_attempt(
                video_id,
                time.perf_counter() - started,
                detail=str(status.get("reason") or "vision unavailable"),
            )
            pending_updates.append(
                {
                    "video_id": video_id,
                    "caption": "",
                    "labels": [],
                    "curiosity_types": [],
                    "scroll_stoppers": [],
                }
            )
            failures += 1
            continue
        path = thumbnail_path(video_id)
        if not path.exists():
            downloaded = download_thumbnail(video_id)
            if downloaded is None:
                log_caption_attempt(
                    video_id,
                    time.perf_counter() - started,
                    download_failed=True,
                )
                failures += 1
                continue
            path = downloaded
        try:
            described = describe_thumbnail(path, video_id=video_id, force=True)
        except Exception as exc:
            log_caption_attempt(
                video_id,
                time.perf_counter() - started,
                gemini_error=exc,
            )
            pending_updates.append(
                {
                    "video_id": video_id,
                    "caption": "",
                    "labels": [],
                    "curiosity_types": [],
                    "scroll_stoppers": [],
                }
            )
            failures += 1
            continue
        log_caption_attempt(
            video_id,
            time.perf_counter() - started,
            empty_tags=_caption_returned_without_tags(described),
        )
        pending_updates.append(
            {
                "video_id": video_id,
                "caption": described.get("caption") or "",
                "labels": list(described.get("labels") or []),
                "curiosity_types": list(described.get("curiosity_types") or []),
                "scroll_stoppers": list(described.get("scroll_stoppers") or []),
            }
        )
        redone += 1
    if pending_updates:
        update_captions(pending_updates)
        finalize_writes(compact=False)
    summary = stats()
    summary.update(
        {
            "reasoning_captions_found": len(bad_ids),
            "redone": redone,
            "caption_failures": failures,
            "vision": status,
        }
    )
    return summary
