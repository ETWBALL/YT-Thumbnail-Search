from __future__ import annotations

import time
from typing import Any

import numpy as np

from thumbnail_search.config import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    SAVED_RESULT_LIMIT,
    TEXT_CANDIDATES,
    VECTOR_CANDIDATES,
)
from thumbnail_search.embed import get_embedder
from thumbnail_search.filters import apply_channel_sort, apply_filters, apply_sort
from thumbnail_search.ranking import dedupe_videos, diversify_channels, merge_hybrid_results
from thumbnail_search.rerank import rerank_results
from thumbnail_search.sessions import SearchExpired, decode_cursor, encode_cursor, load_search, save_search
from thumbnail_search.shorts import normalize_is_short
from thumbnail_search.store import fetch_channel_videos, fetch_video, fetch_videos, text_search, vector_search


RESULT_FIELDS = [
    "video_id",
    "title",
    "channel",
    "channel_id",
    "thumbnail_url",
    "views",
    "ocr_text",
    "score",
    "outlier_score",
    "match",
    "match_reasons",
    "matched_terms",
    "caption",
    "labels",
    "curiosity_types",
    "scroll_stoppers",
    "rerank_score",
    "rerank_reason",
    "image_score",
    "text_score",
    "match_source",
    "upload_date",
    "duration",
    "language",
    "category",
    "subscriber_count",
    "exact_text_match",
    "is_short",
]


def parse_exclude(exclude: str | list[str] | None) -> set[str]:
    if not exclude:
        return set()
    if isinstance(exclude, list):
        values = exclude
    else:
        values = str(exclude).split(",")
    return {item.strip() for item in values if item and item.strip()}


def parse_rerank_flag(value: Any) -> bool:
    if value is None or value is False:
        return False
    if value is True:
        return True
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def clamp_limit(limit: int | None) -> int:
    size = DEFAULT_PAGE_SIZE if limit is None else int(limit)
    return max(1, min(MAX_PAGE_SIZE, size))


def _public_result(row: dict[str, Any]) -> dict[str, Any]:
    result = {}
    for field in RESULT_FIELDS:
        value = row.get(field)
        if field in {"labels", "curiosity_types", "scroll_stoppers", "match_reasons", "matched_terms"}:
            result[field] = list(value or [])
        elif field == "rerank_score":
            result[field] = None if value is None else round(float(value), 6)
        elif field == "rerank_reason":
            result[field] = value
        elif isinstance(value, float):
            result[field] = round(value, 6)
        else:
            result[field] = value
    if not result.get("match"):
        result["match"] = "visual"
    if result.get("caption") is None:
        result["caption"] = ""
    result["channel_id"] = row.get("channel_id")
    result["is_short"] = normalize_is_short(row.get("is_short"))
    return result


def _page_from_session(
    session: dict[str, Any],
    offset: int,
    limit: int,
    exclude: set[str],
) -> dict[str, Any]:
    ordered_ids: list[str] = list(session["video_ids"])
    if exclude:
        ordered_ids = [video_id for video_id in ordered_ids if video_id not in exclude]
    page_ids = ordered_ids[offset : offset + limit]
    stored = fetch_videos(page_ids)
    scores = session.get("scores") or {}
    results = []
    for video_id in page_ids:
        row = stored.get(video_id)
        if not row:
            continue
        meta = scores.get(video_id) or {}
        merged = {**row, **meta}
        results.append(_public_result(merged))
    next_offset = offset + limit
    next_cursor = encode_cursor(session["search_id"], next_offset) if next_offset < len(ordered_ids) else None
    payload = {
        "search_id": session["search_id"],
        "next_cursor": next_cursor,
        "results": results,
        "query": session.get("query"),
        "video_id": session.get("video_id"),
        "sort": session.get("sort"),
        "rerank": session.get("rerank"),
        "rerank_status": session.get("rerank_status"),
        "count": len(results),
        "total": len(ordered_ids),
        "query_ms": session.get("query_ms"),
        "storage_requests": None,
    }
    if session.get("channel") is not None or session.get("channel_id"):
        payload["channel"] = session.get("channel")
        payload["channel_id"] = session.get("channel_id")
    return payload


def _save_ranked_session(
    ranked: list[dict[str, Any]],
    *,
    query: str | None,
    video_id: str | None,
    sort: str | None,
    rerank: bool,
    rerank_status: dict[str, Any] | None,
    exclude: set[str],
    channel: str | None = None,
    channel_id: str | None = None,
) -> dict[str, Any]:
    filtered = [row for row in ranked if row["video_id"] not in exclude]
    scores = {}
    video_ids = []
    for row in filtered:
        video_ids.append(row["video_id"])
        scores[row["video_id"]] = {
            "score": row.get("score"),
            "image_score": row.get("image_score"),
            "text_score": row.get("text_score"),
            "match": row.get("match"),
            "match_source": row.get("match_source"),
            "match_reasons": row.get("match_reasons") or [],
            "matched_terms": row.get("matched_terms") or [],
            "rerank_score": row.get("rerank_score"),
            "exact_text_match": row.get("exact_text_match"),
        }
    payload = {
        "query": query,
        "video_id": video_id,
        "sort": sort or "match",
        "rerank": rerank,
        "rerank_status": rerank_status,
        "video_ids": video_ids,
        "scores": scores,
        "channel": channel,
        "channel_id": channel_id,
    }
    search_id = save_search(payload)
    payload["search_id"] = search_id
    return payload


def _fill_image_scores(query_vector: np.ndarray, image_hits: list[dict[str, Any]], text_hits: list[dict[str, Any]]) -> None:
    known = {row["video_id"]: row for row in image_hits}
    missing = [hit["video_id"] for hit in text_hits if hit["video_id"] not in known]
    stored = fetch_videos(missing, include_embedding=True) if missing else {}
    for hit in text_hits:
        if hit["video_id"] in known:
            hit["image_score"] = known[hit["video_id"]].get("image_score", 0.0)
            continue
        row = stored.get(hit["video_id"])
        if row and row.get("embedding") is not None:
            vector = np.asarray(row["embedding"], dtype=np.float32)
            hit["image_score"] = float(
                np.dot(query_vector, vector)
                / (np.linalg.norm(query_vector) * np.linalg.norm(vector) + 1e-12)
            )


def rank_text_query(
    query: str,
    *,
    sort: str | None = None,
    rerank: bool = False,
    filters: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    embedder = get_embedder()
    query_vector = embedder.embed_query(query)
    image_hits = vector_search(query_vector, VECTOR_CANDIDATES, filters=filters)
    text_hits = text_search(query, TEXT_CANDIDATES, filters=filters)
    _fill_image_scores(query_vector, image_hits, text_hits)
    ranked = merge_hybrid_results(query, image_hits, text_hits, SAVED_RESULT_LIMIT)
    ranked = apply_filters(ranked, filters)
    rerank_status = None
    if rerank:
        ranked, rerank_status = rerank_results(query, ranked)
    ranked = apply_sort(ranked, sort)
    ranked = diversify_channels(dedupe_videos(ranked))
    for row in ranked:
        row.setdefault("rerank_score", None)
    return ranked[:SAVED_RESULT_LIMIT], rerank_status


def search_text(
    query: str,
    limit: int = DEFAULT_PAGE_SIZE,
    *,
    sort: str | None = None,
    rerank: Any = False,
    cursor: str | None = None,
    exclude: str | list[str] | None = None,
    filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    page_size = clamp_limit(limit)
    excluded = parse_exclude(exclude)
    if cursor:
        search_id, offset = decode_cursor(cursor)
        session = load_search(search_id)
        session["search_id"] = search_id
        return _page_from_session(session, offset, page_size, excluded)

    query = (query or "").strip()
    if not query:
        raise ValueError("Query must not be empty")
    started = time.perf_counter()
    ranked, rerank_status = rank_text_query(
        query,
        sort=sort,
        rerank=parse_rerank_flag(rerank),
        filters=filters,
    )
    session = _save_ranked_session(
        ranked,
        query=query,
        video_id=None,
        sort=sort,
        rerank=parse_rerank_flag(rerank),
        rerank_status=rerank_status,
        exclude=excluded,
    )
    session["query_ms"] = round((time.perf_counter() - started) * 1000, 3)
    return _page_from_session(session, 0, page_size, set())


def search_similar(
    video_id: str,
    limit: int = DEFAULT_PAGE_SIZE,
    *,
    sort: str | None = None,
    cursor: str | None = None,
    exclude: str | list[str] | None = None,
    filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    page_size = clamp_limit(limit)
    excluded = parse_exclude(exclude)
    if cursor:
        search_id, offset = decode_cursor(cursor)
        session = load_search(search_id)
        session["search_id"] = search_id
        return _page_from_session(session, offset, page_size, excluded)

    started = time.perf_counter()
    stored = fetch_video(video_id, include_embedding=True)
    if stored is None:
        raise KeyError(video_id)
    embedding = stored.get("embedding")
    if embedding is None:
        raise RuntimeError(f"Video {video_id} has no stored embedding")
    query_vector = np.asarray(embedding, dtype=np.float32)
    hits = vector_search(query_vector, SAVED_RESULT_LIMIT + 1, filters=filters)
    ranked = []
    for hit in hits:
        if hit["video_id"] == video_id:
            continue
        hit["score"] = hit.get("image_score") or 0.0
        hit["text_score"] = 0.0
        hit["match"] = "visual"
        hit["match_source"] = "image"
        hit["match_reasons"] = ["image"]
        hit["matched_terms"] = []
        hit["rerank_score"] = None
        hit["exact_text_match"] = False
        ranked.append(hit)
    ranked = apply_filters(ranked, filters)
    ranked = apply_sort(ranked, sort)
    ranked = diversify_channels(dedupe_videos(ranked))
    session = _save_ranked_session(
        ranked[:SAVED_RESULT_LIMIT],
        query=None,
        video_id=video_id,
        sort=sort,
        rerank=False,
        rerank_status=None,
        exclude=excluded,
    )
    session["query_ms"] = round((time.perf_counter() - started) * 1000, 3)
    return _page_from_session(session, 0, page_size, set())


def search_image(
    query_vector: np.ndarray,
    limit: int = DEFAULT_PAGE_SIZE,
    *,
    sort: str | None = None,
    rerank: Any = False,
    exclude: str | list[str] | None = None,
    filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    page_size = clamp_limit(limit)
    excluded = parse_exclude(exclude)
    started = time.perf_counter()
    hits = vector_search(query_vector, SAVED_RESULT_LIMIT, filters=filters)
    ranked = []
    for hit in hits:
        hit["score"] = hit.get("image_score") or 0.0
        hit["text_score"] = 0.0
        hit["match"] = "visual"
        hit["match_source"] = "image"
        hit["match_reasons"] = ["image"]
        hit["matched_terms"] = []
        hit["rerank_score"] = None
        hit["exact_text_match"] = False
        ranked.append(hit)
    ranked = apply_filters(ranked, filters)
    rerank_status = None
    use_rerank = parse_rerank_flag(rerank)
    if use_rerank:
        ranked, rerank_status = rerank_results("uploaded image", ranked)
    ranked = apply_sort(ranked, sort)
    ranked = diversify_channels(dedupe_videos(ranked))
    session = _save_ranked_session(
        ranked[:SAVED_RESULT_LIMIT],
        query=None,
        video_id=None,
        sort=sort,
        rerank=use_rerank,
        rerank_status=rerank_status,
        exclude=excluded,
    )
    session["query_ms"] = round((time.perf_counter() - started) * 1000, 3)
    return _page_from_session(session, 0, page_size, set())


def search_channel(
    channel_id: str,
    limit: int = DEFAULT_PAGE_SIZE,
    *,
    sort: str | None = None,
    cursor: str | None = None,
    exclude: str | list[str] | None = None,
    filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    page_size = clamp_limit(limit)
    excluded = parse_exclude(exclude)
    if cursor:
        search_id, offset = decode_cursor(cursor)
        session = load_search(search_id)
        session["search_id"] = search_id
        return _page_from_session(session, offset, page_size, excluded)

    channel_id = (channel_id or "").strip()
    if not channel_id:
        raise ValueError("channel_id is required unless cursor is provided")
    started = time.perf_counter()
    rows = fetch_channel_videos(channel_id)
    if not rows:
        raise KeyError(channel_id)
    channel_name = next((row.get("channel") for row in rows if row.get("channel")), None)
    ranked = apply_filters(rows, filters)
    ranked = apply_channel_sort(ranked, sort)
    ranked = dedupe_videos(ranked)
    for row in ranked:
        row.setdefault("score", None)
        row.setdefault("match", "visual")
        row.setdefault("match_reasons", [])
        row.setdefault("matched_terms", [])
        row.setdefault("rerank_score", None)
        row.setdefault("exact_text_match", False)
    session = _save_ranked_session(
        ranked,
        query=None,
        video_id=None,
        sort=(sort or "newest"),
        rerank=False,
        rerank_status=None,
        exclude=excluded,
        channel=channel_name,
        channel_id=channel_id,
    )
    session["query_ms"] = round((time.perf_counter() - started) * 1000, 3)
    return _page_from_session(session, 0, page_size, set())
