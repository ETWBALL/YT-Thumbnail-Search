from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from thumbnail_search.caption import vision_status
from thumbnail_search.rerank import rerank_status
from thumbnail_search.search import search_similar, search_text
from thumbnail_search.sessions import SearchExpired
from thumbnail_search.store import StorageConfigError, schema_ready, stats, table_exists

app = FastAPI(
    title="YouTube Thumbnail Search",
    description="Search YouTube thumbnails by visual description or printed text.",
    version="0.2.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class SearchRequest(BaseModel):
    query: str | None = None
    q: str | None = None
    limit: int = Field(36, ge=1, le=48)
    sort: str | None = None
    rerank: bool | str | None = None
    cursor: str | None = None
    exclude: str | None = None


class SimilarRequest(BaseModel):
    video_id: str = Field(..., min_length=1)
    limit: int = Field(36, ge=1, le=48)
    sort: str | None = None
    cursor: str | None = None
    exclude: str | None = None


def _filters_from_query(
    min_outlier: float | None,
    max_outlier: float | None,
    min_views: int | None,
    max_views: int | None,
    min_subscribers: int | None,
    max_subscribers: int | None,
    published_after: str | None,
    published_before: str | None,
    min_duration: int | None,
    max_duration: int | None,
    language: str | None,
    curiosity_type: str | None = None,
    scroll_stopper: str | None = None,
) -> dict[str, Any]:
    return {
        "min_outlier": min_outlier,
        "max_outlier": max_outlier,
        "min_views": min_views,
        "max_views": max_views,
        "min_subscribers": min_subscribers,
        "max_subscribers": max_subscribers,
        "published_after": published_after,
        "published_before": published_before,
        "min_duration": min_duration,
        "max_duration": max_duration,
        "language": language,
        "curiosity_type": curiosity_type,
        "scroll_stopper": scroll_stopper,
    }


def _require_index() -> None:
    try:
        ready = table_exists()
    except StorageConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not ready:
        raise HTTPException(status_code=503, detail="Index is not built yet")
    if not schema_ready():
        raise HTTPException(
            status_code=503,
            detail="Index schema is missing search fields. Rebuild or migrate the index with a write command.",
        )


@app.get("/health")
def health() -> dict:
    try:
        ready = table_exists()
        index = stats() if ready else {"thumbnails": 0, "channels": 0}
    except StorageConfigError as exc:
        return {
            "ok": False,
            "index": {"thumbnails": 0, "channels": 0},
            "error": str(exc),
            "vision": vision_status(),
            "rerank": rerank_status(),
        }
    payload = {
        "ok": ready,
        "index": index,
        "vision": vision_status(),
        "rerank": rerank_status(),
    }
    return payload


@app.get("/stats")
def get_stats() -> dict:
    _require_index()
    return stats()


@app.get("/api/search")
@app.get("/search")
def get_search(
    q: str | None = Query(None, description="Visual description or printed thumbnail text"),
    limit: int = Query(36, ge=1, le=48),
    sort: str | None = Query(None, description="match or outlier"),
    rerank: str | None = Query(None, description="Optional AI rerank flag"),
    cursor: str | None = Query(None, description="Cursor from a previous page"),
    exclude: str | None = Query(None, description="Comma-separated video IDs to omit"),
    min_outlier: float | None = None,
    max_outlier: float | None = None,
    min_views: int | None = None,
    max_views: int | None = None,
    min_subscribers: int | None = None,
    max_subscribers: int | None = None,
    published_after: str | None = None,
    published_before: str | None = None,
    min_duration: int | None = None,
    max_duration: int | None = None,
    language: str | None = None,
    curiosity_type: str | None = Query(None, description="Comma-separated curiosity type slugs"),
    scroll_stopper: str | None = Query(None, description="Comma-separated scroll stopper slugs"),
) -> dict:
    _require_index()
    if not cursor and not (q or "").strip():
        raise HTTPException(status_code=400, detail="q is required unless cursor is provided")
    try:
        return search_text(
            q or "",
            limit=limit,
            sort=sort,
            rerank=rerank,
            cursor=cursor,
            exclude=exclude,
            filters=_filters_from_query(
                min_outlier,
                max_outlier,
                min_views,
                max_views,
                min_subscribers,
                max_subscribers,
                published_after,
                published_before,
                min_duration,
                max_duration,
                language,
                curiosity_type,
                scroll_stopper,
            ),
        )
    except SearchExpired as exc:
        raise HTTPException(status_code=410, detail="Saved search expired") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/search")
@app.post("/search")
def post_search(body: SearchRequest) -> dict:
    return get_search(
        q=body.q or body.query,
        limit=body.limit,
        sort=body.sort,
        rerank=None if body.rerank is None else str(body.rerank),
        cursor=body.cursor,
        exclude=body.exclude,
    )


@app.get("/api/similar")
@app.get("/similar")
def get_similar(
    video_id: str | None = Query(None),
    limit: int = Query(36, ge=1, le=48),
    sort: str | None = None,
    cursor: str | None = None,
    exclude: str | None = None,
    min_outlier: float | None = None,
    max_outlier: float | None = None,
    min_views: int | None = None,
    max_views: int | None = None,
    min_subscribers: int | None = None,
    max_subscribers: int | None = None,
    published_after: str | None = None,
    published_before: str | None = None,
    min_duration: int | None = None,
    max_duration: int | None = None,
    language: str | None = None,
    curiosity_type: str | None = Query(None, description="Comma-separated curiosity type slugs"),
    scroll_stopper: str | None = Query(None, description="Comma-separated scroll stopper slugs"),
) -> dict:
    _require_index()
    if not cursor and not (video_id or "").strip():
        raise HTTPException(status_code=400, detail="video_id is required unless cursor is provided")
    try:
        return search_similar(
            video_id or "",
            limit=limit,
            sort=sort,
            cursor=cursor,
            exclude=exclude,
            filters=_filters_from_query(
                min_outlier,
                max_outlier,
                min_views,
                max_views,
                min_subscribers,
                max_subscribers,
                published_after,
                published_before,
                min_duration,
                max_duration,
                language,
                curiosity_type,
                scroll_stopper,
            ),
        )
    except SearchExpired as exc:
        raise HTTPException(status_code=410, detail="Saved search expired") from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown video id: {video_id}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/similar/{video_id}")
def get_similar_by_path(
    video_id: str,
    limit: int = Query(36, ge=1, le=48),
    sort: str | None = None,
    cursor: str | None = None,
    exclude: str | None = None,
) -> dict:
    return get_similar(video_id=video_id, limit=limit, sort=sort, cursor=cursor, exclude=exclude)


@app.post("/api/similar")
@app.post("/similar")
def post_similar(body: SimilarRequest) -> dict:
    return get_similar(
        video_id=body.video_id,
        limit=body.limit,
        sort=body.sort,
        cursor=body.cursor,
        exclude=body.exclude,
    )
