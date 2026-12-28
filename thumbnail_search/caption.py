from __future__ import annotations

import base64
import contextvars
import json
import logging
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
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
    CEREBRAS_API_BASE,
    GROQ_API_BASE,
    NVIDIA_API_BASE,
    OPENROUTER_API_BASE,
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
    "No caption provider key is available. Set GEMINI_API_KEY, or a fallback "
    "key (GROQ_API_KEY, NVIDIA_API_KEY, or OPENROUTER_API_KEY). Caption, labels, "
    "curiosity types, and scroll stoppers were left empty rather than invented."
)
REASONING_PREFIXES = (
    "The user wants",
    "The user wants a description",
)


class CaptionParseError(RuntimeError):
    """Raised when a model response has no usable caption JSON."""


class CaptionRequestError(RuntimeError):
    """A Gemini caption request failed. `reason` is safe to log."""

    def __init__(self, reason: str, status_code: int | None = None):
        self.reason = redact_secrets(reason)
        self.status_code = status_code
        super().__init__(self.reason)


TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}
logger = logging.getLogger(__name__)

PROVIDER_ENV = {
    "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "nvidia": "NVIDIA_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "cerebras": "CEREBRAS_API_KEY",
    "cloudflare": "CLOUDFLARE_API_TOKEN",
}
_CHAT_API_BASES = {
    "groq": GROQ_API_BASE,
    "nvidia": NVIDIA_API_BASE,
    "openrouter": OPENROUTER_API_BASE,
    "cerebras": CEREBRAS_API_BASE,
}


def _chat_api_base(provider: str) -> str:
    if provider == "cloudflare":
        account_id = (os.environ.get("CLOUDFLARE_ACCOUNT_ID") or "").strip()
        return f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1"
    return _CHAT_API_BASES[provider]


@dataclass(frozen=True)
class CaptionModel:
    """One vision model in the caption fallback chain."""

    provider: str
    model_id: str
    structured_json: bool = True


# Strongest free vision models first, switching provider early so one Google
# outage does not burn the whole chain. OpenRouter is last: its free tier is
# about 50 requests a day without purchased credits, and its free Gemma models
# run on Google AI Studio, so they are not in this list.
CAPTION_CHAIN: tuple[CaptionModel, ...] = (
    CaptionModel("cerebras", "qwen-3.8-27b"),
    CaptionModel("gemini", "gemini-helium"),
    CaptionModel("cloudflare", "@cf/qwen/qwen3.8-27b"),
    CaptionModel("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
    CaptionModel("gemini", "gemini-4-hydrogen"),
    CaptionModel("nvidia", "z-ai/glm-5.3-flash"),
    CaptionModel("gemini", "gemini-3.8-flash"),
    CaptionModel("nvidia", "minimaxai/minimax-m3.1-flash"),
    CaptionModel("gemini", "gemini-3.6-flash"),
    CaptionModel("nvidia", "thinkingmachines/inkling-2-small"),
    CaptionModel("gemini", "gemma-4-31b-it"),
    CaptionModel("gemini", "gemma-4-26b-a4b-it"),
    CaptionModel("groq", "qwen/qwen3.8-27b"),
    CaptionModel("gemini", "gemini-3.5-flash-lite"),
    CaptionModel("gemini", "gemini-3.1-flash-lite"),
    CaptionModel("nvidia", "thinkingmachines/inkling-2-mini"),
    # Step 5 Preview does not support structured JSON output.
    CaptionModel("nvidia", "stepfun-ai/step-5-preview", structured_json=False),
)
# Checked against OpenRouter on Dec 26, 2026. None of these endpoints are
# served by Google AI Studio. Nano Omni has no response_format support.
# Particle-1 accepts images; it is a coding model, so it stays last.
OPENROUTER_CHAIN: tuple[CaptionModel, ...] = (
    CaptionModel("openrouter", "nvidia/nemotron-3.5-super-vl:free"),
    CaptionModel(
        "openrouter",
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
        structured_json=False,
    ),
    CaptionModel("openrouter", "particle-ai/particle-1:free"),
)

_caption_trace: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar(
    "caption_trace",
    default={"model": "", "tried": ""},
)


def iter_caption_models() -> tuple[CaptionModel, ...]:
    return CAPTION_CHAIN + OPENROUTER_CHAIN


def clear_caption_trace() -> None:
    _caption_trace.set({"model": "", "tried": ""})


def current_caption_trace() -> dict[str, str]:
    value = _caption_trace.get()
    return {"model": value.get("model") or "", "tried": value.get("tried") or ""}


def _set_trace(model: str, tried: list[str]) -> None:
    _caption_trace.set({"model": model, "tried": ",".join(tried)})

_SECRET_ENV_NAMES = (
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "NVIDIA_API_KEY",
    "OPENROUTER_API_KEY",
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
    re.compile(r"\bgsk_[A-Za-z0-9]{10,}\b"),
    re.compile(r"\bnvapi-[A-Za-z0-9_\-]{10,}\b"),
    re.compile(r"\bsk-or-v1-[A-Za-z0-9]{10,}\b"),
    re.compile(r"\bcsk-[A-Za-z0-9]{10,}\b"),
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


def groq_api_key() -> str:
    return (os.environ.get("GROQ_API_KEY") or "").strip()


def nvidia_api_key() -> str:
    return (os.environ.get("NVIDIA_API_KEY") or "").strip()


def openrouter_api_key() -> str:
    return (os.environ.get("OPENROUTER_API_KEY") or "").strip()


def cerebras_api_key() -> str:
    return (os.environ.get("CEREBRAS_API_KEY") or "").strip()


def cloudflare_api_key() -> str:
    if not (os.environ.get("CLOUDFLARE_ACCOUNT_ID") or "").strip():
        return ""
    return (os.environ.get("CLOUDFLARE_API_TOKEN") or "").strip()


def provider_keys(provider: str) -> list[str]:
    """All API keys for a provider, deduplicated, in configured order.

    Sources, merged: the base env var (e.g. GEMINI_API_KEY), a
    comma-separated list (GEMINI_API_KEYS), and numbered vars
    (GEMINI_API_KEY_2 ... GEMINI_API_KEY_10). This lets several
    accounts' keys rotate so one account's quota is not the ceiling.
    """
    env_name = PROVIDER_ENV.get(provider, "")
    if not env_name:
        return []
    values: list[str] = []
    base_key = {
        "gemini": gemini_api_key,
        "groq": groq_api_key,
        "nvidia": nvidia_api_key,
        "openrouter": openrouter_api_key,
        "cerebras": cerebras_api_key,
        "cloudflare": cloudflare_api_key,
    }[provider]()
    values.append(base_key)
    values.extend((os.environ.get(env_name + "S") or "").split(","))
    for index in range(2, 11):
        values.append(os.environ.get(f"{env_name}_{index}") or "")
    keys: list[str] = []
    for value in values:
        key = value.strip()
        if key and key not in keys:
            keys.append(key)
    return keys


def _provider_key(provider: str) -> str:
    keys = provider_keys(provider)
    return keys[0] if keys else ""


_KEY_COUNTERS: dict[str, int] = {}
_KEY_COUNTER_LOCK = threading.Lock()


def _next_key_index(provider: str, count: int) -> int:
    with _KEY_COUNTER_LOCK:
        index = _KEY_COUNTERS.get(provider, 0)
        _KEY_COUNTERS[provider] = index + 1
    return index % count if count else 0


def vision_available() -> bool:
    return any(_provider_key(provider) for provider in PROVIDER_ENV)


def vision_status() -> dict[str, Any]:
    for model in iter_caption_models():
        if _provider_key(model.provider):
            return {
                "available": True,
                "provider": model.provider,
                "model": model.model_id,
            }
    return {
        "available": False,
        "provider": "none",
        "model": CAPTION_CHAIN[0].model_id,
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
    for reader in (gemini_api_key, groq_api_key, nvidia_api_key, openrouter_api_key):
        key = reader()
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
    model: str = "",
    tried: str = "",
) -> str:
    """Log one caption attempt. Empty tags are recorded separately from failures."""
    safe_id = redact_secrets(str(video_id or "")).replace(" ", "")
    trace = current_caption_trace()
    # A download never called a model, so a trace left by an earlier thumbnail stays out of this line.
    if download_failed:
        model_id = ""
        tried_ids = ""
    else:
        model_id = model or trace.get("model") or ""
        tried_ids = tried or trace.get("tried") or ""
    clear_caption_trace()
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
        f"empty_tags={str(tags_empty).lower()} "
        f"model={model_id or '-'} tried={tried_ids or '-'}"
    )
    if reason:
        message = f"{message} reason={reason}"
    # Failures and empty-tag results stay visible when logging is left at its default.
    if download_failed or gemini_failed or tags_empty:
        logger.warning(message)
    else:
        logger.info(message)
    return message


def _log_model(video_id: str | None, model: CaptionModel, outcome: str, reason: str = "") -> None:
    safe_id = redact_secrets(str(video_id or "-")).replace(" ", "") or "-"
    message = (
        f"caption model video_id={safe_id} provider={model.provider} "
        f"model={model.model_id} outcome={outcome}"
    )
    if reason:
        message = f"{message} reason={redact_secrets(reason)}"
    if outcome == "produced":
        logger.info(message)
    else:
        logger.warning(message)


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


CAPTION_DETAIL_LINES = (
    "People and characters: how many there are, who they are if they are popular, their expression, pose, clothing, and what they are doing. Include game characters, mascots, and cartoons.",
    "Faces and emotion: shock, anger, joy, fear, or a calm look, and whether a face is a close-up or fills most of the frame.",
    "Text on the image: copy the visible words, numbers, prices, and percentages as written.",
    "Objects and products: name each important object, brand, logo, and product, plus its color and condition if that matters.",
    "Symbols and graphics: arrows, circles, checkmarks, X marks, emojis, flags, icons, and badges, and what each one points at.",
    "Money and numbers: cash, coins, charts, and any big number, and what that number seems to refer to.",
    "Places: the setting, indoor or outdoor, any landmark, city, or recognizable location, plus time of day and weather if visible.",
    "Games and media: the game, including retro games, the console or platform, and any app or interface such as Discord, iMessage, or a browser.",
    "Animals, food, and vehicles: name them and describe what they are doing.",
    "Layout: before-and-after, split screen, comparison, collage, or a single scene, and where the main subject sits.",
    "Look: photo, illustration, 3D render, or screenshot, plus the main colors and whether the image is bright, dark, or high contrast.",
    "Action: what is happening, including danger or movement, and the relationship between the people and objects.",
    "Topic: what the thumbnail appears to be about, based only on what is visible.",
    "Clothing, accessories, hats, glasses, uniforms, costumes, and distinctive hair.",
    "Gestures, pointing, gaze direction, and who is looking at whom.",
    "Where each main thing sits: left, right, center, foreground, or background, and what is partly hidden.",
    "Camera framing: close-up, wide shot, overhead, or low angle.",
    "Readable text style: placement, color, bold or outlined lettering, and any words that are cut off. Copy misspellings as shown.",
    "Speech bubbles, stickers, watermarks, channel logos, and badges in a corner.",
    "Brands, company logos, app icons, and product packaging text.",
    "Charts, diagrams, maps, lists, checklists, and whether a chart goes up or down.",
    "Screens inside the thumbnail: phones, computers, TVs, and what those screens show.",
    "Game details beyond the title: pixel art or modern graphics, controllers, HUD elements, health bars, and minimaps.",
    "Sports: the sport, teams, jerseys, scoreboards, trophies, and medals.",
    "Rooms and outdoor places: kitchen, office, bedroom, street, beach, mountain, and any holiday decorations.",
    "Effects: fire, smoke, water, motion blur, glow, outlines around a subject, and black-and-white or neon color.",
    "Counts: how many people, objects, or panels there are.",
    "Condition: new, old, broken, packaged, or being unboxed.",
    "Fictional characters, shows, movies, and music artists, named only when recognizable from what is visible.",
)


def _tags_only_prompt() -> str:
    return (
        "Classify this YouTube thumbnail. Reply with JSON only: "
        '{"labels":[],"curiosity_types":[],"scroll_stoppers":[]}\n'
        "Choose zero or more labels from this fixed list only: "
        + ", ".join(FIXED_LABELS)
        + ".\nChoose zero or more curiosity_types using these slugs only:\n"
        + curiosity_prompt_lines()
        + "\nChoose zero or more scroll_stoppers using these slugs only:\n"
        + scroll_stopper_prompt_lines()
    )


def _prompt() -> str:
    details = "\n".join(f"- {line}" for line in CAPTION_DETAIL_LINES)
    return (
        "Describe this YouTube thumbnail so that someone who knows nothing about it "
        "can understand exactly what is going on and what the thumbnail is about. "
        "Write the caption in as much detail as possible. One short sentence is not enough. "
        "Three or four sentences is not a limit. If a complete description needs more than "
        "three or four sentences, write more than three or four sentences. "
        "Cover every visible item in the list below. When something is unclear, say that it "
        "is unclear instead of guessing. "
        "Name a famous person who is visible only when you recognize them. "
        "Do not guess a name when you are unsure. If you are unsure who someone is, "
        "describe them without inventing a name.\n"
        + details
        + "\nThen choose zero or more labels from this fixed list only: "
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
        if isinstance(parsed, dict) and (
            str(parsed.get("caption") or "").strip()
            or "curiosity_types" in parsed
            or "scroll_stoppers" in parsed
        ):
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
        if isinstance(parsed, dict) and (
            str(parsed.get("caption") or "").strip()
            or "curiosity_types" in parsed
            or "scroll_stoppers" in parsed
        ):
            return parsed
    return None


def _parse_caption_payload(content: str, tags_only: bool = False) -> dict[str, Any]:
    parsed = extract_caption_json(content)
    if parsed is None:
        raise CaptionParseError("Model response did not contain a JSON object with a caption")
    caption = str(parsed.get("caption") or "").strip()
    if tags_only:
        caption = ""
    elif not caption or is_reasoning_caption(caption):
        raise CaptionParseError("Model response caption was empty or reasoning text")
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


def _caption_request_error(reason: str, status_code: int | None = None) -> CaptionRequestError:
    return CaptionRequestError(redact_secrets(reason), status_code=status_code)


# Circuit breaker: a model that is quota-dead or repeatedly failing is
# skipped for the rest of the process instead of being retried (with
# retries and timeouts) for every thumbnail.
_BREAKER_LOCK = threading.Lock()
# key -> epoch when the breaker half-opens again. A 429 is usually a
# per-minute limit, so the breaker cools down instead of killing the
# model+key for the whole run.
_DEAD_MODELS: dict[str, float] = {}
_MODEL_FAILURES: dict[str, int] = {}
BREAKER_COOLDOWN_429_SECONDS = float(os.environ.get("THUMBNAIL_BREAKER_COOLDOWN_429_SECONDS") or 120)
BREAKER_COOLDOWN_FAILURE_SECONDS = float(
    os.environ.get("THUMBNAIL_BREAKER_COOLDOWN_FAILURE_SECONDS") or 300
)
_PROVIDER_SEMAPHORES = {
    "gemini": threading.BoundedSemaphore(6),
    "nvidia": threading.BoundedSemaphore(4),
    "groq": threading.BoundedSemaphore(5),
    "openrouter": threading.BoundedSemaphore(5),
    "cerebras": threading.BoundedSemaphore(8),
    "cloudflare": threading.BoundedSemaphore(5),
}


def reset_caption_circuit_breaker() -> None:
    with _BREAKER_LOCK:
        _DEAD_MODELS.clear()
        _MODEL_FAILURES.clear()


def _model_is_dead(model: CaptionModel, key_index: int = 0) -> bool:
    key = f"{model.provider}:{model.model_id}:{key_index}"
    with _BREAKER_LOCK:
        until = _DEAD_MODELS.get(key)
        if until is None:
            return False
        if time.time() >= until:
            del _DEAD_MODELS[key]
            _MODEL_FAILURES.pop(key, None)
            return False
        return True


def _record_model_failure(
    model: CaptionModel, exc: BaseException, key_index: int = 0
) -> None:
    key = f"{model.provider}:{model.model_id}:{key_index}"
    status = getattr(exc, "status_code", None)
    with _BREAKER_LOCK:
        _MODEL_FAILURES[key] = _MODEL_FAILURES.get(key, 0) + 1
        if status == 429:
            _DEAD_MODELS[key] = time.time() + BREAKER_COOLDOWN_429_SECONDS
        elif _MODEL_FAILURES[key] >= 3:
            _DEAD_MODELS[key] = time.time() + BREAKER_COOLDOWN_FAILURE_SECONDS


def _record_model_success(model: CaptionModel, key_index: int = 0) -> None:
    with _BREAKER_LOCK:
        _MODEL_FAILURES.pop(f"{model.provider}:{model.model_id}:{key_index}", None)


def _request_for(
    model: CaptionModel,
    path: Path,
    key: str | None = None,
    tags_only: bool = False,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    api_key = _provider_key(model.provider) if key is None else key
    image_b64 = _encode_image(path)
    if model.provider == "gemini":
        url = f"{GEMINI_API_BASE}/models/{model.model_id}:generateContent"
        headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
        body: dict[str, Any] = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": _tags_only_prompt() if tags_only else _prompt()},
                        {"inline_data": {"mime_type": "image/jpeg", "data": image_b64}},
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
            },
        }
        return url, headers, body

    url = f"{_chat_api_base(model.provider)}/chat/completions"
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    if model.provider == "openrouter":
        headers["X-Title"] = "YT-Thumbnail-Search"
    body = {
        "model": model.model_id,
        "temperature": 0,
        "max_tokens": 512 if tags_only else 4096,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _tags_only_prompt() if tags_only else _prompt()},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                    },
                ],
            }
        ],
    }
    if model.structured_json:
        body["response_format"] = {"type": "json_object"}
    return url, headers, body


def _extract_openai_text(payload: dict[str, Any]) -> str:
    if payload.get("error"):
        raise RuntimeError("response contained an error")
    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("response contained no choices")
    message = (choices[0] or {}).get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        texts = []
        for part in content:
            if isinstance(part, str):
                texts.append(part)
                continue
            if not isinstance(part, dict):
                continue
            if part.get("type") in {"reasoning", "thinking"}:
                continue
            text = str(part.get("text") or "")
            if text:
                texts.append(text)
        content = "\n".join(texts)
    text = str(content or "").strip()
    if not text:
        raise RuntimeError("response content was empty")
    return text


def _extract_model_text(model: CaptionModel, payload: dict[str, Any]) -> str:
    if model.provider == "gemini":
        return _extract_text(payload)
    return _extract_openai_text(payload)


def _post_model(model: CaptionModel, path: Path, tags_only: bool = False, key: str | None = None) -> str:
    key = key if key is not None else _provider_key(model.provider)
    if not key:
        raise _caption_request_error(f"{PROVIDER_ENV[model.provider]} is not set")
    url, headers, body = _request_for(model, path, key, tags_only=tags_only)
    attempts = max(1, int(GEMINI_MAX_RETRIES))
    last_error: CaptionRequestError | None = None
    for attempt in range(attempts):
        try:
            response = httpx.post(
                url,
                headers=headers,
                json=body,
                timeout=GEMINI_TIMEOUT_SECONDS,
            )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            if isinstance(exc, httpx.TimeoutException):
                last_error = _caption_request_error("timeout")
            else:
                last_error = _caption_request_error("transport error")
            if attempt + 1 < attempts:
                time.sleep(min(32, 2**attempt))
            continue
        if response.status_code in TRANSIENT_STATUS:
            last_error = _caption_request_error(f"HTTP {response.status_code}", status_code=response.status_code)
            if attempt + 1 < attempts:
                time.sleep(min(32, 2**attempt))
            continue
        if response.status_code >= 400:
            raise _caption_request_error(f"HTTP {response.status_code}", status_code=response.status_code)
        try:
            payload = response.json()
        except ValueError as exc:
            raise _caption_request_error(f"empty or unreadable response: {exc}") from exc
        try:
            text = _extract_model_text(model, payload)
        except RuntimeError as exc:
            raise _caption_request_error(f"empty or unreadable response: {exc}") from exc
        if not str(text or "").strip():
            raise _caption_request_error("empty or unreadable response")
        return text
    raise last_error or _caption_request_error("caption request failed")


def _post_gemini(path: Path) -> str:
    return _post_model(CaptionModel("gemini", GEMINI_CAPTION_MODEL), path)


def _cached_caption_is_finished(cached: dict[str, Any]) -> bool:
    caption = str(cached.get("caption") or "").strip()
    if not caption or is_reasoning_caption(caption):
        return False
    return bool(cached.get("curiosity_types") or cached.get("scroll_stoppers"))


def _describe_with_fallbacks(path: Path, video_id: str | None, tags_only: bool = False) -> dict[str, Any]:
    tried: list[str] = []
    last_error: BaseException | None = None
    for model in iter_caption_models():
        keys = provider_keys(model.provider)
        if not keys:
            env_name = PROVIDER_ENV[model.provider]
            _log_model(video_id, model, "skipped", f"{env_name} is not set")
            continue
        # Round-robin the starting key so load spreads across accounts;
        # on a quota failure, rotate to the next key for the same model
        # before falling through to the next model.
        start = _next_key_index(model.provider, len(keys))
        order = [(start + offset) % len(keys) for offset in range(len(keys))]
        attempted_model = False
        for key_index in order:
            if _model_is_dead(model, key_index):
                continue
            if not attempted_model:
                tried.append(model.model_id)
                attempted_model = True
            semaphore = _PROVIDER_SEMAPHORES.get(model.provider)
            try:
                if semaphore is not None:
                    semaphore.acquire()
                try:
                    text = _post_model(
                        model, path, tags_only=tags_only, key=keys[key_index]
                    )
                finally:
                    if semaphore is not None:
                        semaphore.release()
                parsed = _parse_caption_payload(text, tags_only=tags_only)
            except Exception as exc:
                last_error = exc
                _record_model_failure(model, exc, key_index)
                _log_model(
                    video_id,
                    model,
                    "failed",
                    f"key {key_index + 1}/{len(keys)}: {gemini_failure_reason(exc)}",
                )
                if getattr(exc, "status_code", None) == 429:
                    continue  # quota on this account: try the next key
                break  # other failures: next model, not next key
            _record_model_success(model, key_index)
            _log_model(video_id, model, "produced", f"key {key_index + 1}/{len(keys)}")
            _set_trace(model.model_id, tried)
            return parsed
        if not attempted_model:
            _log_model(video_id, model, "skipped", "circuit breaker open on all keys")
    _set_trace("", tried)
    if last_error is not None:
        raise last_error
    raise _caption_request_error(UNAVAILABLE_REASON)


def describe_thumbnail(path: Path, video_id: str | None = None, force: bool = False, tags_only: bool = False) -> dict[str, Any]:
    """Return caption, labels, curiosity types, and scroll stoppers.

    A cached caption is reused only when it already has a caption and at least
    one curiosity type or scroll stopper. If every provider key is missing,
    every field stays empty.
    """
    if video_id and not force:
        cached = get_cached_caption(video_id)
        if cached is not None and _cached_caption_is_finished(cached):
            _set_trace("", [])
            return {
                "caption": cached["caption"],
                "labels": cached["labels"],
                "curiosity_types": cached["curiosity_types"],
                "scroll_stoppers": cached["scroll_stoppers"],
            }
    if not vision_available():
        _set_trace("", [])
        return dict(EMPTY_DESCRIPTION)

    description = _describe_with_fallbacks(path, video_id, tags_only=tags_only)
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


def test_provider_keys() -> list[dict[str, Any]]:
    """Ping every configured key once with a 1-token request.

    Reports provider, key index, and HTTP status only — never key values.
    """
    import httpx

    results: list[dict[str, Any]] = []
    probes = {
        "gemini": "gemini-3.5-flash-lite",
        "groq": "qwen/qwen3.8-27b",
        "nvidia": "z-ai/glm-5.3-flash",
        "openrouter": "nvidia/nemotron-3.5-super-vl:free",
        "cerebras": "qwen-3.8-27b",
        "cloudflare": "@cf/qwen/qwen3.8-27b",
    }
    for provider, model_id in probes.items():
        keys = provider_keys(provider)
        if not keys:
            results.append({"provider": provider, "keys": 0, "status": "not configured"})
            continue
        for index, key in enumerate(keys):
            try:
                if provider == "gemini":
                    response = httpx.post(
                        f"{GEMINI_API_BASE}/models/{model_id}:generateContent",
                        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                        json={
                            "contents": [{"parts": [{"text": "hi"}]}],
                            "generationConfig": {"maxOutputTokens": 1},
                        },
                        timeout=30,
                    )
                else:
                    response = httpx.post(
                        f"{_chat_api_base(provider)}/chat/completions",
                        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                        json={
                            "model": model_id,
                            "messages": [{"role": "user", "content": "hi"}],
                            "max_tokens": 1,
                        },
                        timeout=30,
                    )
                status = response.status_code
                detail = "ok" if status == 200 else response.text[:160].replace("\n", " ")
            except Exception as exc:  # network errors etc.
                status = 0
                detail = f"{type(exc).__name__}: {exc}"[:160]
            results.append(
                {
                    "provider": provider,
                    "key": f"{index + 1}/{len(keys)}",
                    "model": model_id,
                    "status": status,
                    "detail": detail,
                }
            )
            print(f"{provider} key {index + 1}/{len(keys)} ({model_id}): {status} {detail}")
    return results
