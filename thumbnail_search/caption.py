from __future__ import annotations

import base64
import json
import logging
import os
import re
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


class CaptionRequestError(RuntimeError):
    """A Gemini caption request failed. `reason` is safe to log."""

    def __init__(self, reason: str):
        self.reason = redact_secrets(reason)
        super().__init__(self.reason)


TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}
logger = logging.getLogger(__name__)

_SECRET_ENV_NAMES = (
    "GEMINI_API_KEY",
    "THUMBNAIL_RERANK_API_KEY",
    "THUMBNAIL_VISION_API_KEY",
    "OPENAI_API_KEY",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "R2_ACCOUNT_ID",
    "THUMBNAIL_LANCEDB_URI",
)
_SECRET_PATTERNS = (
    re.compile(r"([?&#](?:key|api_key|api-key|access_key|secret)=)[^&\s\"']+", re.I),
    re.compile(r"((?:x-goog-api-key|authorization|api-key)\s*[:=]\s*)\S+", re.I),
    re.compile(r"\b(Bearer\s+)\S+", re.I),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{10,}\b"),
)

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


def _redact_match(match: re.Match[str]) -> str:
    if match.lastindex:
        return f"{match.group(1)}[REDACTED]"
    return "[REDACTED]"


def redact_secrets(text: str) -> str:
    """Remove API keys and secret-bearing URLs from text that may be logged."""
    redacted = str(text or "")
    secrets: list[str] = []
    key = gemini_api_key()
    if len(key) >= 8:
        secrets.append(key)
    for name in _SECRET_ENV_NAMES:
        value = (os.environ.get(name) or "").strip()
        if len(value) >= 8:
            secrets.append(value)
    for secret in sorted(set(secrets), key=len, reverse=True):
        redacted = redacted.replace(secret, "[REDACTED]")
    for pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(_redact_match, redacted)
    return redacted.replace("\r", " ").replace("\n", " ")


def gemini_failure_reason(exc: BaseException) -> str:
    """Classify a Gemini caption failure into a loggable reason.

    The reason is one of: timeout, transport error, an HTTP status, an empty or
    unreadable response, or the redacted exception message.
    """
    if isinstance(exc, CaptionRequestError):
        return redact_secrets(exc.reason)
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.TransportError):
        return "transport error"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    text = redact_secrets(str(exc).strip() or exc.__class__.__name__)
    status = re.search(r"\bHTTP (\d{3})\b", text)
    if status:
        return f"HTTP {status.group(1)}"
    lowered = text.lower()
    if "timeout" in lowered:
        return "timeout"
    if "transport error" in lowered:
        return "transport error"
    if isinstance(exc, (CaptionParseError, json.JSONDecodeError)) or _looks_unreadable(lowered):
        if lowered.startswith("empty or unreadable response"):
            return text
        return f"empty or unreadable response: {text}"
    return text


def _looks_unreadable(lowered: str) -> bool:
    markers = (
        "no candidates",
        "did not contain a json",
        "empty or reasoning",
        "unreadable",
        "expecting value",
    )
    return any(marker in lowered for marker in markers)


def log_caption_attempt(
    video_id: str,
    elapsed_seconds: float,
    *,
    download_failed: bool = False,
    gemini_error: BaseException | None = None,
    empty_tags: bool = False,
    detail: str = "",
) -> str:
    """Log one caption attempt. Empty tags are recorded separately from failures."""
    safe_id = redact_secrets(str(video_id or "")).replace(" ", "")
    gemini_failed = gemini_error is not None and not download_failed
    tags_empty = bool(empty_tags) and not download_failed and gemini_error is None
    if download_failed:
        reason = "thumbnail download failed"
    elif gemini_error is not None:
        reason = gemini_failure_reason(gemini_error)
    elif tags_empty:
        reason = "caption returned with no curiosity types or scroll stoppers"
    else:
        reason = redact_secrets(detail) if detail else ""
    elapsed = max(0.0, float(elapsed_seconds))
    message = (
        f"caption attempt video_id={safe_id} elapsed_s={elapsed:.3f} "
        f"download_failed={str(download_failed).lower()} "
        f"gemini_failed={str(gemini_failed).lower()} "
        f"empty_tags={str(tags_empty).lower()}"
    )
    if reason:
        message = f"{message} reason={reason}"
    # Failures and empty-tag results stay visible when logging is left at its default.
    if download_failed or gemini_failed or tags_empty:
        logger.warning(message)
    else:
        logger.info(message)
    return message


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


def _caption_request_error(reason: str) -> CaptionRequestError:
    return CaptionRequestError(redact_secrets(reason))


def _post_gemini(path: Path) -> str:
    key = gemini_api_key()
    if not key:
        raise _caption_request_error(UNAVAILABLE_REASON)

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

    last_error: CaptionRequestError | None = None
    for attempt in range(GEMINI_MAX_RETRIES):
        try:
            response = httpx.post(
                url,
                headers=headers,
                json=body,
                timeout=GEMINI_TIMEOUT_SECONDS,
            )
            if response.status_code in TRANSIENT_STATUS:
                last_error = _caption_request_error(f"HTTP {response.status_code}")
                time.sleep(min(32, 2 ** attempt))
                continue
            if response.status_code >= 400:
                raise _caption_request_error(f"HTTP {response.status_code}")
            try:
                payload = response.json()
            except ValueError as exc:
                raise _caption_request_error(f"empty or unreadable response: {exc}") from exc
            try:
                text = _extract_text(payload)
            except RuntimeError as exc:
                raise _caption_request_error(f"empty or unreadable response: {exc}") from exc
            if not str(text or "").strip():
                raise _caption_request_error("empty or unreadable response")
            return text
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            if isinstance(exc, httpx.TimeoutException):
                last_error = _caption_request_error("timeout")
            else:
                last_error = _caption_request_error("transport error")
            time.sleep(min(32, 2 ** attempt))
    raise last_error or _caption_request_error("Gemini caption request failed")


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
