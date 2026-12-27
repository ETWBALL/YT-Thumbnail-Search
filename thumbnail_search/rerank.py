from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

import httpx

from thumbnail_search.config import (
    RERANK_API_BASE,
    RERANK_API_KEY,
    RERANK_CACHE_PATH,
    RERANK_CANDIDATES,
    RERANK_MODEL,
    ensure_data_dirs,
)

UNAVAILABLE_REASON = (
    "No rerank model or API key is configured. Set THUMBNAIL_RERANK_API_KEY, "
    "THUMBNAIL_VISION_API_KEY, or OPENAI_API_KEY. Rerank scores were not invented."
)


def rerank_available() -> bool:
    return bool(RERANK_API_KEY)


def rerank_status() -> dict[str, Any]:
    if rerank_available():
        return {"available": True, "model": RERANK_MODEL, "base": RERANK_API_BASE}
    return {"available": False, "reason": UNAVAILABLE_REASON}


def _connect() -> sqlite3.Connection:
    ensure_data_dirs()
    conn = sqlite3.connect(RERANK_CACHE_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS rerank_cache (
            cache_key TEXT PRIMARY KEY,
            score REAL NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def _cache_key(query: str, video_id: str) -> str:
    raw = f"{RERANK_MODEL}|{query.strip().lower()}|{video_id}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_cached_score(query: str, video_id: str) -> float | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT score FROM rerank_cache WHERE cache_key = ?",
            (_cache_key(query, video_id),),
        ).fetchone()
    return None if row is None else float(row[0])


def get_cached_scores(query: str, video_ids: list[str]) -> dict[str, float]:
    """Batch cache read: one connection/query instead of one per candidate."""
    if not video_ids:
        return {}
    keys = {_cache_key(query, video_id): video_id for video_id in video_ids}
    placeholders = ", ".join("?" for _ in keys)
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT cache_key, score FROM rerank_cache WHERE cache_key IN ({placeholders})",
            list(keys),
        ).fetchall()
    return {keys[key]: float(score) for key, score in rows if key in keys}


def set_cached_scores(query: str, scores: dict[str, float]) -> None:
    if not scores:
        return
    with _connect() as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO rerank_cache (cache_key, score) VALUES (?, ?)",
            [(_cache_key(query, video_id), float(score)) for video_id, score in scores.items()],
        )
        conn.commit()


def set_cached_score(query: str, video_id: str, score: float) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO rerank_cache (cache_key, score) VALUES (?, ?)",
            (_cache_key(query, video_id), float(score)),
        )
        conn.commit()


def _candidate_blurb(row: dict[str, Any]) -> str:
    labels = row.get("labels") or []
    if isinstance(labels, list):
        labels_text = ", ".join(labels)
    else:
        labels_text = str(labels)
    return (
        f"id={row['video_id']}; title={row.get('title') or ''}; "
        f"ocr={row.get('ocr_text') or ''}; caption={row.get('caption') or ''}; "
        f"labels={labels_text}"
    )


def _score_batch(query: str, rows: list[dict[str, Any]]) -> dict[str, float]:
    prompt = (
        "Score how well each YouTube thumbnail matches the query. "
        "Return JSON only: {\"scores\":[{\"video_id\":\"...\",\"score\":0.0}]} "
        "Scores must be between 0 and 1. Query: "
        + query
        + "\nCandidates:\n"
        + "\n".join(_candidate_blurb(row) for row in rows)
    )
    headers = {"Authorization": f"Bearer {RERANK_API_KEY}", "Content-Type": "application/json"}
    payload = {
        "model": RERANK_MODEL,
        "temperature": 0,
        "messages": [{"role": "user", "content": prompt}],
    }
    response = httpx.post(
        f"{RERANK_API_BASE.rstrip('/')}/chat/completions",
        headers=headers,
        json=payload,
        timeout=20.0,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text.replace("json", "", 1).strip()
    parsed = json.loads(text)
    scores: dict[str, float] = {}
    for item in parsed.get("scores") or []:
        video_id = str(item.get("video_id") or "")
        if not video_id:
            continue
        scores[video_id] = max(0.0, min(1.0, float(item.get("score") or 0.0)))
    return scores


def rerank_results(query: str, rows: list[dict[str, Any]], limit: int = RERANK_CANDIDATES) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    status = rerank_status()
    if not status["available"]:
        for row in rows:
            row["rerank_score"] = None
            row["rerank_reason"] = None
        status["ran"] = False
        return rows, status

    head = rows[:limit]
    tail = rows[limit:]
    cached = get_cached_scores(query, [row["video_id"] for row in head])
    missing = [row for row in head if row["video_id"] not in cached]
    if missing:
        try:
            scored = _score_batch(query, missing)
        except Exception as exc:
            for row in rows:
                row["rerank_score"] = None
            return rows, {
                "available": True,
                "ran": False,
                "reason": f"Rerank model call failed: {exc}",
            }
        fresh = {
            row["video_id"]: scored[row["video_id"]]
            for row in missing
            if scored.get(row["video_id"]) is not None
        }
        set_cached_scores(query, fresh)
        cached.update(fresh)

    kept: list[dict[str, Any]] = []
    for row in head:
        score = cached.get(row["video_id"])
        row["rerank_score"] = score
        if score is None or score >= 0.45:
            kept.append(row)
    kept.sort(
        key=lambda row: (
            -(float(row["rerank_score"]) if row.get("rerank_score") is not None else -1.0),
            -float(row.get("score") or 0.0),
            row["video_id"],
        )
    )
    for row in tail:
        row["rerank_score"] = None
    status["ran"] = True
    return kept + tail, status
