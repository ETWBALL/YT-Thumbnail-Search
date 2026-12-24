from __future__ import annotations

import base64
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx

from thumbnail_search.config import (
    CAPTION_CACHE_PATH,
    FIXED_LABELS,
    GEMINI_API_BASE,
    GEMINI_API_KEY,
    GEMINI_CAPTION_MODEL,
    GEMINI_MAX_RETRIES,
    GEMINI_TIMEOUT_SECONDS,
    ensure_data_dirs,
)

UNAVAILABLE_REASON = (
    "GEMINI_API_KEY is not available. Caption and labels were left empty rather than invented."
)
TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}


def gemini_api_key() -> str:
    # Read at call time so a process started after .env is loaded still sees the key.
    from thumbnail_search import config

    return (config.GEMINI_API_KEY or "").strip()


def vision_available() -> bool:
    return bool(gemini_api_key())


def vision_status() -> dict[str, Any]:
    if vision_available():
        return {
            "available": True,
            "provider": "gemini",
            "model": GEMINI_CAPTION_MODEL,
        }
    return {
        "available": False,
        "provider": "gemini",
        "model": GEMINI_CAPTION_MODEL,
        "reason": UNAVAILABLE_REASON,
    }


def _connect() -> sqlite3.Connection:
    ensure_data_dirs()
    conn = sqlite3.connect(CAPTION_CACHE_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS captions (
            video_id TEXT PRIMARY KEY,
            caption TEXT NOT NULL,
            labels TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def get_cached_caption(video_id: str) -> tuple[str, list[str]] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT caption, labels FROM captions WHERE video_id = ?",
            (video_id,),
        ).fetchone()
    if row is None:
        return None
    try:
        labels = json.loads(row[1])
    except json.JSONDecodeError:
        labels = []
    if not isinstance(labels, list):
        labels = []
    return str(row[0] or ""), [str(item) for item in labels]


def set_cached_caption(video_id: str, caption: str, labels: list[str]) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO captions (video_id, caption, labels) VALUES (?, ?, ?)",
            (video_id, caption, json.dumps(labels)),
        )
        conn.commit()


def _encode_image(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _prompt() -> str:
    return (
        "Describe this YouTube thumbnail in one short caption. "
        "Then choose zero or more labels from this fixed list only: "
        + ", ".join(FIXED_LABELS)
        + '. Reply with JSON only: {"caption":"...","labels":["..."]}'
    )


def _parse_caption_payload(content: str) -> tuple[str, list[str]]:
    text = (content or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return text[:240], []
    caption = str(parsed.get("caption") or "").strip()
    raw_labels = parsed.get("labels") or []
    allowed = {label.lower(): label for label in FIXED_LABELS}
    labels: list[str] = []
    for item in raw_labels:
        key = str(item).strip().lower()
        if key in allowed and allowed[key] not in labels:
            labels.append(allowed[key])
    return caption, labels


def _extract_text(payload: dict[str, Any]) -> str:
    candidates = payload.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini caption response contained no candidates")
    parts = (((candidates[0] or {}).get("content") or {}).get("parts")) or []
    texts = [str(part.get("text") or "") for part in parts if part.get("text")]
    return "\n".join(texts).strip()


def _post_gemini(path: Path) -> str:
    key = gemini_api_key()
    if not key:
        raise RuntimeError(UNAVAILABLE_REASON)

    url = f"{GEMINI_API_BASE}/models/{GEMINI_CAPTION_MODEL}:generateContent"
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": _prompt()},
                    {
                        "inline_data": {
                            "mime_type": "image/jpeg",
                            "data": _encode_image(path),
                        }
                    },
                ],
            }
        ],
        "generationConfig": {
            "temperature": 0,
            "responseMimeType": "application/json",
        },
    }
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": key,
    }

    last_error = "Gemini caption request failed"
    for attempt in range(GEMINI_MAX_RETRIES):
        try:
            response = httpx.post(
                url,
                headers=headers,
                json=body,
                timeout=GEMINI_TIMEOUT_SECONDS,
            )
            if response.status_code in TRANSIENT_STATUS:
                last_error = f"Gemini caption request returned HTTP {response.status_code}"
                time.sleep(min(32, 2 ** attempt))
                continue
            if response.status_code >= 400:
                raise RuntimeError(f"Gemini caption request returned HTTP {response.status_code}")
            return _extract_text(response.json())
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = f"Gemini caption request failed: {exc.__class__.__name__}"
            time.sleep(min(32, 2 ** attempt))
    raise RuntimeError(last_error)


def describe_thumbnail(path: Path, video_id: str | None = None) -> tuple[str, list[str]]:
    """Return a short caption and labels from the fixed list.

    Captions are cached by video id. If GEMINI_API_KEY is missing, both fields stay empty.
    """
    if video_id:
        cached = get_cached_caption(video_id)
        if cached is not None:
            return cached
    if not vision_available():
        return "", []

    content = _post_gemini(path)
    caption, labels = _parse_caption_payload(content)
    if video_id:
        set_cached_caption(video_id, caption, labels)
    return caption, labels
