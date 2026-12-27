from __future__ import annotations

import copy
import json
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np

from thumbnail_search import config
from thumbnail_search.config import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    SAVED_RESULT_LIMIT,
    TEXT_CANDIDATES,
    VECTOR_CANDIDATES,
)
from thumbnail_search.embed import get_embedder
from thumbnail_search.filters import apply_channel_sort, apply_filters, apply_sort
from thumbnail_search.query_parse import (
    apply_query_constraints,
    merge_parsed_filters,
    parse_query,
)
from thumbnail_search.ranking import dedupe_videos, diversify_channels, merge_hybrid_results
from thumbnail_search.rerank import rerank_results
from thumbnail_search.sessions import SearchExpired, decode_cursor, encode_cursor, load_search, save_search
from thumbnail_search.handles import normalize_handle
from thumbnail_search.shorts import normalize_is_short
from thumbnail_search.store import (
    browse_search,
    fetch_channel_videos,
    fetch_embeddings,
    fetch_video,
    fetch_videos,
    storage_uri,
    table_version,
    text_search,
    vector_search,
)


RESULT_FIELDS = [
    "video_id",
    "title",
    "channel",
    "channel_id",
    "channel_handle",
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
    "blended_score",
    "similarity",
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


# Repeat-search and query-embedding caches. Keyed by table version so a
# fresh index write naturally invalidates them; TTL bounds staleness when
# the version is not visible yet.
_SEARCH_CACHE: OrderedDict[str, tuple[float, Any]] = OrderedDict()
_SEARCH_CACHE_LOCK = threading.Lock()
_EMBED_CACHE: OrderedDict[str, np.ndarray] = OrderedDict()
_EMBED_CACHE_LOCK = threading.Lock()


def _cache_get(cache: OrderedDict, lock: threading.Lock, key: str, ttl: float):
    now = time.monotonic()
    with lock:
        item = cache.get(key)
        if item is None:
            return None
        stored_at, value = item
        if ttl and now - stored_at > ttl:
            cache.pop(key, None)
            return None
        cache.move_to_end(key)
        return value


def _cache_put(cache: OrderedDict, lock: threading.Lock, key: str, value: Any, max_entries: int) -> None:
    with lock:
        cache[key] = (time.monotonic(), value)
        cache.move_to_end(key)
        while len(cache) > max(1, max_entries):
            cache.popitem(last=False)


def clear_search_caches() -> None:
    with _SEARCH_CACHE_LOCK:
        _SEARCH_CACHE.clear()
    with _EMBED_CACHE_LOCK:
        _EMBED_CACHE.clear()


def _embed_query_cached(query: str) -> np.ndarray:
    embedder = get_embedder()
    key = f"{id(embedder)}:" + " ".join(query.strip().lower().split())
    cached = _cache_get(_EMBED_CACHE, _EMBED_CACHE_LOCK, key, ttl=3600)
    if cached is not None:
        return cached.copy()
    vector = np.asarray(embedder.embed_query(query), dtype=np.float32)
    _cache_put(_EMBED_CACHE, _EMBED_CACHE_LOCK, key, vector.copy(), max_entries=256)
    return vector


def _search_cache_key(kind: str, **parts: Any) -> str:
    return json.dumps(
        {"kind": kind, "uri": storage_uri(), "version": table_version(), **parts},
        sort_keys=True,
        default=str,
    )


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
    result["channel_handle"] = normalize_handle(row.get("channel_handle"))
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
        "timings_ms": session.get("timings_ms"),
        "storage_requests": None,
    }
    if session.get("channel") is not None or session.get("channel_id"):
        payload["channel"] = session.get("channel")
        payload["channel_id"] = session.get("channel_id")
        payload["channel_handle"] = session.get("channel_handle")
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
    channel_handle: str | None = None,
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
            "blended_score": row.get("blended_score"),
            "similarity": row.get("similarity"),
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
        "channel_handle": normalize_handle(channel_handle),
    }
    search_id = save_search(payload)
    payload["search_id"] = search_id
    payload["_ranked_rows"] = filtered
    return payload


def _first_page(session: dict[str, Any], limit: int) -> dict[str, Any]:
    """Page 1 from rows already in memory; no extra LanceDB fetch."""
    ranked = session.pop("_ranked_rows", [])
    page = ranked[:limit]
    next_cursor = (
        encode_cursor(session["search_id"], limit) if limit < len(ranked) else None
    )
    payload = {
        "search_id": session["search_id"],
        "next_cursor": next_cursor,
        "results": [_public_result(row) for row in page],
        "query": session.get("query"),
        "video_id": session.get("video_id"),
        "sort": session.get("sort"),
        "rerank": session.get("rerank"),
        "rerank_status": session.get("rerank_status"),
        "count": len(page),
        "total": len(ranked),
        "query_ms": session.get("query_ms"),
        "timings_ms": session.get("timings_ms"),
        "storage_requests": None,
    }
    if session.get("channel") is not None or session.get("channel_id"):
        payload["channel"] = session.get("channel")
        payload["channel_id"] = session.get("channel_id")
        payload["channel_handle"] = session.get("channel_handle")
    return payload


def _fill_image_scores(query_vector: np.ndarray, image_hits: list[dict[str, Any]], text_hits: list[dict[str, Any]]) -> None:
    known = {row["video_id"]: row for row in image_hits}
    missing = [hit["video_id"] for hit in text_hits if hit["video_id"] not in known]
    stored = fetch_embeddings(missing) if missing else {}
    query = np.asarray(query_vector, dtype=np.float32)
    query_norm = float(np.linalg.norm(query)) or 1.0
    # One matrix multiply for every text-only candidate instead of a
    # Python loop recomputing norms per row.
    pending = [
        hit for hit in text_hits
        if hit["video_id"] not in known and stored.get(hit["video_id"]) is not None
    ]
    if pending:
        matrix = np.asarray([stored[hit["video_id"]] for hit in pending], dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1)
        norms[norms == 0] = 1.0
        scores = (matrix @ query) / (norms * query_norm)
        for hit, score in zip(pending, scores):
            hit["image_score"] = float(score)
    for hit in text_hits:
        if hit["video_id"] in known:
            hit["image_score"] = known[hit["video_id"]].get("image_score", 0.0)
        elif "image_score" not in hit:
            hit["image_score"] = 0.0


def rank_text_query(
    query: str,
    *,
    sort: str | None = None,
    rerank: bool = False,
    filters: dict[str, Any] | None = None,
    timings: dict[str, float] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    timings = timings if timings is not None else {}
    parsed = parse_query(query)
    filters = merge_parsed_filters(filters, parsed)
    search_text_value = parsed.search_text
    if not search_text_value:
        # Operator-only query such as type:story stopper:face.
        rows = browse_search(SAVED_RESULT_LIMIT, filters=filters)
        for row in rows:
            row.setdefault("score", 0.0)
            row.setdefault("image_score", 0.0)
            row.setdefault("text_score", 0.0)
            row.setdefault("match", "visual")
            row.setdefault("match_source", "filter")
            row.setdefault("match_reasons", [])
            row.setdefault("matched_terms", [])
            row.setdefault("rerank_score", None)
            row.setdefault("exact_text_match", False)
        ranked = apply_query_constraints(apply_filters(rows, filters), parsed)
        ranked = apply_sort(ranked, sort or "blend")
        ranked = diversify_channels(dedupe_videos(ranked))
        return ranked[:SAVED_RESULT_LIMIT], None
    started = time.perf_counter()
    # Exact/field/exclude constraints are applied after candidate
    # retrieval, so pull a deeper pool when they are present.
    candidate_scale = 3 if parsed.has_constraints else 1
    # Text search does not need the embedding, so it runs while SigLIP
    # embeds the query instead of after it.
    with ThreadPoolExecutor(max_workers=2) as pool:
        text_future = pool.submit(text_search, search_text_value, TEXT_CANDIDATES * candidate_scale, filters)
        embed_started = time.perf_counter()
        query_vector = _embed_query_cached(search_text_value)
        timings["embed"] = round((time.perf_counter() - embed_started) * 1000, 3)
        vector_started = time.perf_counter()
        image_hits = vector_search(query_vector, VECTOR_CANDIDATES * candidate_scale, filters=filters)
        timings["vector_search"] = round((time.perf_counter() - vector_started) * 1000, 3)
        text_hits = text_future.result()
    timings["text_search_parallel_wall"] = round((time.perf_counter() - started) * 1000, 3)
    fill_started = time.perf_counter()
    _fill_image_scores(query_vector, image_hits, text_hits)
    timings["fill_image_scores"] = round((time.perf_counter() - fill_started) * 1000, 3)
    ranked = merge_hybrid_results(search_text_value, image_hits, text_hits, SAVED_RESULT_LIMIT)
    ranked = apply_query_constraints(apply_filters(ranked, filters), parsed)
    rerank_status = None
    if rerank:
        rerank_started = time.perf_counter()
        ranked, rerank_status = rerank_results(search_text_value, ranked)
        timings["rerank"] = round((time.perf_counter() - rerank_started) * 1000, 3)
    # A rerank that actually ran already ordered the head; re-sorting by
    # the pre-rerank score would undo it.
    rerank_ran = bool(rerank_status and rerank_status.get("ran"))
    if not (rerank_ran and (sort or "match").strip().lower() in {"match", ""}):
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
    use_rerank = parse_rerank_flag(rerank)
    cache_key = _search_cache_key(
        "text",
        query=" ".join(query.lower().split()),
        sort=sort or "match",
        rerank=use_rerank,
        filters=filters or {},
        exclude=sorted(excluded),
    )
    cached = _cache_get(
        _SEARCH_CACHE, _SEARCH_CACHE_LOCK, cache_key, ttl=config.SEARCH_CACHE_TTL_SECONDS
    )
    timings: dict[str, float] = {}
    if cached is not None:
        ranked, rerank_status = copy.deepcopy(cached)
        timings["cache_hit"] = 1.0
    else:
        ranked, rerank_status = rank_text_query(
            query,
            sort=sort,
            rerank=use_rerank,
            filters=filters,
            timings=timings,
        )
        _cache_put(
            _SEARCH_CACHE,
            _SEARCH_CACHE_LOCK,
            cache_key,
            copy.deepcopy((ranked, rerank_status)),
            max_entries=config.SEARCH_CACHE_MAX_ENTRIES,
        )
    session = _save_ranked_session(
        ranked,
        query=query,
        video_id=None,
        sort=sort,
        rerank=use_rerank,
        rerank_status=rerank_status,
        exclude=excluded,
    )
    session["query_ms"] = round((time.perf_counter() - started) * 1000, 3)
    session["timings_ms"] = timings
    return _first_page(session, page_size)


def parse_bool_flag(value: Any, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def adjust_query_vector(
    query_vector: np.ndarray,
    more_like: str | list[str] | None = None,
    less_like: str | list[str] | None = None,
) -> np.ndarray:
    """Rocchio-style refinement: move toward more-like, away from less-like."""
    vector = np.asarray(query_vector, dtype=np.float32).copy()
    norm = np.linalg.norm(vector)
    if norm:
        vector = vector / norm
    for ids, weight in ((more_like, 0.5), (less_like, -0.35)):
        parsed = sorted(parse_exclude(ids))[:20]
        if not parsed:
            continue
        embeddings = fetch_embeddings(parsed)
        vectors = [
            np.asarray(embeddings[video_id], dtype=np.float32)
            for video_id in parsed
            if embeddings.get(video_id) is not None
        ]
        if vectors:
            vector = vector + weight * np.mean(vectors, axis=0)
    norm = np.linalg.norm(vector)
    return vector / norm if norm else vector


def _rank_image_hits(
    hits: list[dict[str, Any]],
    *,
    sort: str | None,
    filters: dict[str, Any] | None,
    diversify: bool,
    min_similarity: float | None,
    exclude_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    ranked = []
    for hit in hits:
        if exclude_ids and hit["video_id"] in exclude_ids:
            continue
        similarity = max(-1.0, min(1.0, float(hit.get("image_score") or 0.0)))
        if min_similarity is not None and similarity < min_similarity:
            continue
        hit["similarity"] = round(similarity, 6)
        hit["score"] = similarity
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
    ranked = dedupe_videos(ranked)
    if diversify:
        ranked = diversify_channels(ranked)
    return ranked


def search_similar(
    video_id: str,
    limit: int = DEFAULT_PAGE_SIZE,
    *,
    sort: str | None = None,
    cursor: str | None = None,
    exclude: str | list[str] | None = None,
    filters: dict[str, Any] | None = None,
    diversify: Any = False,
    min_similarity: float | None = None,
    more_like: str | list[str] | None = None,
    less_like: str | list[str] | None = None,
) -> dict[str, Any]:
    page_size = clamp_limit(limit)
    excluded = parse_exclude(exclude)
    if cursor:
        search_id, offset = decode_cursor(cursor)
        session = load_search(search_id)
        session["search_id"] = search_id
        return _page_from_session(session, offset, page_size, excluded)

    started = time.perf_counter()
    embedding = fetch_embeddings([video_id]).get(video_id)
    if embedding is None:
        # Distinguish unknown video from a row missing its embedding.
        if fetch_video(video_id) is None:
            raise KeyError(video_id)
    if embedding is None:
        raise RuntimeError(f"Video {video_id} has no stored embedding")
    query_vector = adjust_query_vector(
        np.asarray(embedding, dtype=np.float32), more_like, less_like
    )
    hits = vector_search(query_vector, SAVED_RESULT_LIMIT + 1, filters=filters)
    ranked = _rank_image_hits(
        hits,
        sort=sort,
        filters=filters,
        diversify=parse_bool_flag(diversify),
        min_similarity=min_similarity,
        exclude_ids={video_id},
    )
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
    session["timings_ms"] = {"total": session["query_ms"]}
    return _first_page(session, page_size)


def search_image(
    query_vector: np.ndarray,
    limit: int = DEFAULT_PAGE_SIZE,
    *,
    sort: str | None = None,
    rerank: Any = False,
    exclude: str | list[str] | None = None,
    filters: dict[str, Any] | None = None,
    diversify: Any = False,
    min_similarity: float | None = None,
    more_like: str | list[str] | None = None,
    less_like: str | list[str] | None = None,
) -> dict[str, Any]:
    # rerank is accepted for backward compatibility but ignored: the
    # metadata reranker scores against text, which cannot judge image
    # similarity and only disturbs the strict similarity ordering.
    page_size = clamp_limit(limit)
    excluded = parse_exclude(exclude)
    started = time.perf_counter()
    adjusted = adjust_query_vector(query_vector, more_like, less_like)
    hits = vector_search(adjusted, SAVED_RESULT_LIMIT, filters=filters)
    ranked = _rank_image_hits(
        hits,
        sort=sort,
        filters=filters,
        diversify=parse_bool_flag(diversify),
        min_similarity=min_similarity,
    )
    rerank_status = None
    use_rerank = False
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
    session["timings_ms"] = {"total": session["query_ms"]}
    return _first_page(session, page_size)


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
    channel_handle = next((normalize_handle(row.get("channel_handle")) for row in rows if row.get("channel_handle")), None)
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
        channel_handle=channel_handle,
    )
    session["query_ms"] = round((time.perf_counter() - started) * 1000, 3)
    session["timings_ms"] = {"total": session["query_ms"]}
    return _first_page(session, page_size)
