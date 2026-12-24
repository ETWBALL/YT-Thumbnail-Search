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
    GEMINI_CAPTION_MODEL,
    GEMINI_MAX_RETRIES,
    GEMINI_TIMEOUT_SECONDS,
    ensure_data_dirs,
)
from thumbnail_search.tag_config import (
    curiosity_prompt_lines,
    curiosity_slugs,
    normalize_slug_list,
    scroll_stopper_prompt_lines,
    scroll_stopper_slugs,
)

UNAVAILABLE_REASON = (
    "GEMINI_API_KEY is not available. Caption, labels, curiosity types, and "
    "scroll stoppers were left empty rather than invented."
)
REASONING_PREFIXES = (
    "The user wants",
    "The user wants a description",
)


class CaptionParseError(RuntimeError):
    """Raised when a model response has no usable caption JSON."""
TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}

EMPTY_DESCRIPTION = {
    "caption": "",
    "labels": [],
    "curiosity_types": [],
    "scroll_stoppers": [],
}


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
            labels TEXT NOT NULL,
            curiosity_types TEXT NOT NULL DEFAULT '[]',
            scroll_stoppers TEXT NOT NULL DEFAULT '[]'
        )
        """
    )
    columns = {row[1] for row in conn.execute("PRAGMA table_info(captions)").fetchall()}
    if "curiosity_types" not in columns:
        conn.execute("ALTER TABLE captions ADD COLUMN curiosity_types TEXT NOT NULL DEFAULT '[]'")
    if "scroll_stoppers" not in columns:
        conn.execute("ALTER TABLE captions ADD COLUMN scroll_stoppers TEXT NOT NULL DEFAULT '[]'")
    conn.commit()
    return conn


def _loads_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed]


def get_cached_caption(video_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT caption, labels, curiosity_types, scroll_stoppers
            FROM captions WHERE video_id = ?
            """,
            (video_id,),
        ).fetchone()
    if row is None:
        return None
    return {
        "caption": str(row[0] or ""),
        "labels": _loads_list(row[1]),
        "curiosity_types": normalize_slug_list(_loads_list(row[2]), curiosity_slugs()),
        "scroll_stoppers": normalize_slug_list(_loads_list(row[3]), scroll_stopper_slugs()),
        "tagged": True,
    }


def set_cached_caption(video_id: str, description: dict[str, Any]) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO captions
            (video_id, caption, labels, curiosity_types, scroll_stoppers)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                video_id,
                description.get("caption") or "",
                json.dumps(description.get("labels") or []),
                json.dumps(description.get("curiosity_types") or []),
                json.dumps(description.get("scroll_stoppers") or []),
            ),
        )
        conn.commit()


def _encode_image(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _prompt() -> str:
    return (
        "Describe this YouTube thumbnail in one short caption. "
        "Then choose zero or more labels from this fixed list only: "
        + ", ".join(FIXED_LABELS)
        + ".\nChoose zero or more curiosity_types using these slugs only:\n"
        + curiosity_prompt_lines()
        + "\nChoose zero or more scroll_stoppers using these slugs only:\n"
        + scroll_stopper_prompt_lines()
        + "\nReply with JSON only: "
        + '{"caption":"...","labels":["..."],"curiosity_types":["..."],"scroll_stoppers":["..."]}'
    )


def is_reasoning_caption(caption: str | None) -> bool:
    text = (caption or "").strip()
    return any(text.startswith(prefix) for prefix in REASONING_PREFIXES)


def _strip_fences(text: str) -> str:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned[3:]
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
    return cleaned.strip()


def extract_caption_json(content: str) -> dict[str, Any] | None:
    """Return the first JSON object that contains a caption, if one exists."""
    text = _strip_fences(content)
    if not text:
        return None
    decoder = json.JSONDecoder()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict) and str(parsed.get("caption") or "").strip():
            return parsed
    except json.JSONDecodeError:
        pass
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            parsed, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and str(parsed.get("caption") or "").strip():
            return parsed
    return None


def _parse_caption_payload(content: str) -> dict[str, Any]:
    parsed = extract_caption_json(content)
    if parsed is None:
        raise CaptionParseError("Gemini response did not contain a JSON object with a caption")
    caption = str(parsed.get("caption") or "").strip()
    if not caption or is_reasoning_caption(caption):
        raise CaptionParseError("Gemini response caption was empty or reasoning text")
    raw_labels = parsed.get("labels") or []
    allowed = {label.lower(): label for label in FIXED_LABELS}
    labels: list[str] = []
    for item in raw_labels:
        key = str(item).strip().lower()
        if key in allowed and allowed[key] not in labels:
            labels.append(allowed[key])
    return {
        "caption": caption,
        "labels": labels,
        "curiosity_types": normalize_slug_list(parsed.get("curiosity_types"), curiosity_slugs()),
        "scroll_stoppers": normalize_slug_list(parsed.get("scroll_stoppers"), scroll_stopper_slugs()),
    }


def _extract_text(payload: dict[str, Any]) -> str:
    candidates = payload.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini caption response contained no candidates")
    parts = (((candidates[0] or {}).get("content") or {}).get("parts")) or []
    texts = []
    for part in parts:
        if part.get("thought") is True or part.get("reasoning") is True:
            continue
        text = str(part.get("text") or "")
        if text:
            texts.append(text)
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


def describe_thumbnail(path: Path, video_id: str | None = None, force: bool = False) -> dict[str, Any]:
    """Return caption, labels, curiosity types, and scroll stoppers.

    Results are cached by video id. If GEMINI_API_KEY is missing, every field stays empty.
    """
    if video_id and not force:
        cached = get_cached_caption(video_id)
        if cached is not None and cached.get("caption") and not is_reasoning_caption(cached.get("caption")):
            return {
                "caption": cached["caption"],
                "labels": cached["labels"],
                "curiosity_types": cached["curiosity_types"],
                "scroll_stoppers": cached["scroll_stoppers"],
            }
    if not vision_available():
        return dict(EMPTY_DESCRIPTION)

    content = _post_gemini(path)
    description = _parse_caption_payload(content)
    if video_id:
        set_cached_caption(video_id, description)
    return description


def delete_cached_caption(video_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM captions WHERE video_id = ?", (video_id,))
        conn.commit()


def list_reasoning_cache_ids() -> list[str]:
    with _connect() as conn:
        rows = conn.execute("SELECT video_id, caption FROM captions").fetchall()
    return [video_id for video_id, caption in rows if is_reasoning_caption(caption)]
