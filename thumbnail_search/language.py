from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable

from langdetect import DetectorFactory, LangDetectException, detect_langs

from thumbnail_search.handles import HANDLE_BODY_RE, handle_key, normalize_handle

# Deterministic langdetect results across runs.
DetectorFactory.seed = 0

_ENGLISH_PRIMARY = "en"
_MIN_DETECT_CHARS = 18
_MIN_DETECT_WORDS = 3
_SHORT_WORD_LIMIT = 2
_NON_LATIN_MIN_CHARS = 2

# Significant non-Latin script blocks that indicate a non-English video/channel.
_NON_LATIN_RANGES = (
    (0x0400, 0x04FF),  # Cyrillic
    (0x0500, 0x052F),  # Cyrillic Supplement
    (0x0600, 0x06FF),  # Arabic
    (0x0750, 0x077F),  # Arabic Supplement
    (0x08A0, 0x08FF),  # Arabic Extended-A
    (0x0590, 0x05FF),  # Hebrew
    (0x0900, 0x097F),  # Devanagari
    (0x0980, 0x09FF),  # Bengali
    (0x0A00, 0x0A7F),  # Gurmukhi
    (0x0A80, 0x0AFF),  # Gujarati
    (0x0B00, 0x0B7F),  # Oriya
    (0x0B80, 0x0BFF),  # Tamil
    (0x0C00, 0x0C7F),  # Telugu
    (0x0C80, 0x0CFF),  # Kannada
    (0x0D00, 0x0D7F),  # Malayalam
    (0x0E00, 0x0E7F),  # Thai
    (0x0E80, 0x0EFF),  # Lao
    (0x1000, 0x109F),  # Myanmar
    (0x3040, 0x309F),  # Hiragana
    (0x30A0, 0x30FF),  # Katakana
    (0x3400, 0x4DBF),  # CJK Extension A
    (0x4E00, 0x9FFF),  # CJK Unified Ideographs
    (0xAC00, 0xD7AF),  # Hangul Syllables
    (0x1100, 0x11FF),  # Hangul Jamo
)

_SCRIPT_TO_LANG = (
    ((0x0400, 0x052F), "ru"),
    ((0x0600, 0x06FF), "ar"),
    ((0x0750, 0x077F), "ar"),
    ((0x08A0, 0x08FF), "ar"),
    ((0x0590, 0x05FF), "he"),
    ((0x0900, 0x097F), "hi"),
    ((0x0980, 0x09FF), "bn"),
    ((0x0A00, 0x0A7F), "pa"),
    ((0x0B80, 0x0BFF), "ta"),
    ((0x0C00, 0x0C7F), "te"),
    ((0x0C80, 0x0CFF), "kn"),
    ((0x0D00, 0x0D7F), "ml"),
    ((0x0E00, 0x0E7F), "th"),
    ((0x3040, 0x30FF), "ja"),
    ((0x3400, 0x9FFF), "zh"),
    ((0xAC00, 0xD7AF), "ko"),
    ((0x1100, 0x11FF), "ko"),
)

_WORD_RE = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?|[\u00C0-\u024F]+", re.UNICODE)
_ALNUM_RE = re.compile(r"[0-9A-Za-z\u00C0-\u024F]", re.UNICODE)


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value != value:  # NaN
        return ""
    return str(value).strip()


def normalize_language_tag(value: Any) -> str | None:
    """Return a lowercase BCP-47/ISO primary tag, or None when missing."""
    text = _as_text(value)
    if not text:
        return None
    primary = text.replace("_", "-").split("-", 1)[0].strip().lower()
    if not primary or not primary.isalpha():
        return None
    return primary


def is_explicit_english(value: Any) -> bool | None:
    """True for en / en-*, False for any other explicit language, None if missing."""
    tag = normalize_language_tag(value)
    if tag is None:
        return None
    return tag == _ENGLISH_PRIMARY


def _char_in_ranges(code: int, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(start <= code <= end for start, end in ranges)


def non_latin_script_language(text: str) -> str | None:
    """Return a language guess when text is dominated by a non-Latin script."""
    counts: Counter[str] = Counter()
    for char in text:
        code = ord(char)
        if not _char_in_ranges(code, _NON_LATIN_RANGES):
            continue
        for (start, end), lang in _SCRIPT_TO_LANG:
            if start <= code <= end:
                counts[lang] += 1
                break
        else:
            counts["und"] += 1
    if not counts:
        return None
    total = sum(counts.values())
    if total < _NON_LATIN_MIN_CHARS:
        return None
    lang, count = counts.most_common(1)[0]
    if count < max(_NON_LATIN_MIN_CHARS, total // 2):
        return None
    return lang if lang != "und" else "und"


def is_short_or_ambiguous(text: str) -> bool:
    """True for numbers, names, or 1–2 word titles that should not drive language alone."""
    cleaned = _as_text(text)
    if not cleaned:
        return True
    words = _WORD_RE.findall(cleaned)
    if len(words) <= _SHORT_WORD_LIMIT:
        return True
    letters = sum(1 for char in cleaned if char.isalpha())
    digits = sum(1 for char in cleaned if char.isdigit())
    if letters < _MIN_DETECT_CHARS and digits >= letters:
        return True
    alnum = _ALNUM_RE.findall(cleaned)
    if len(alnum) < _MIN_DETECT_CHARS and len(words) < _MIN_DETECT_WORDS:
        return True
    return False


def combine_detect_text(*parts: Any) -> str:
    chunks = [_as_text(part) for part in parts]
    return " ".join(chunk for chunk in chunks if chunk).strip()


def detect_text_language(text: str) -> str | None:
    """Detect an ISO language code from free text, or None when uncertain."""
    cleaned = _as_text(text)
    if not cleaned:
        return None

    script_lang = non_latin_script_language(cleaned)
    if script_lang:
        return script_lang

    if is_short_or_ambiguous(cleaned):
        return None

    try:
        guesses = detect_langs(cleaned)
    except LangDetectException:
        return None
    if not guesses:
        return None
    top = guesses[0]
    # Short Latin titles are noisy; require a modest confidence.
    if top.prob < 0.55:
        return None
    return normalize_language_tag(top.lang)


def detect_row_language(
    row: dict[str, Any],
    *,
    channel_language: str | None = None,
    use_channel_fallback: bool = True,
) -> str | None:
    """Resolve a row language from metadata, text detection, then channel majority."""
    explicit = is_explicit_english(row.get("language"))
    if explicit is True:
        return _ENGLISH_PRIMARY
    if explicit is False:
        return normalize_language_tag(row.get("language"))

    title = _as_text(row.get("title"))
    ocr = _as_text(row.get("ocr_text"))
    # Short titles must not drive a non-English decision; prefer channel majority.
    if is_short_or_ambiguous(title) and not non_latin_script_language(combine_detect_text(title, ocr)):
        if use_channel_fallback and channel_language:
            return channel_language
        detected_ocr = detect_text_language(ocr) if ocr and not is_short_or_ambiguous(ocr) else None
        return detected_ocr

    combined = combine_detect_text(title, ocr)
    detected = detect_text_language(combined)
    if detected:
        return detected
    if use_channel_fallback and channel_language:
        return channel_language
    return None


def is_english_language(code: str | None) -> bool:
    return normalize_language_tag(code) == _ENGLISH_PRIMARY


def is_english_row(
    row: dict[str, Any],
    *,
    channel_language: str | None = None,
    default_when_unknown: bool = True,
) -> bool:
    """Return whether a video should be treated as English.

    Unknown / ambiguous rows default to English so null-language English channels
    are not deleted; ingestion can still require confidence before writing ``en``.
    """
    code = detect_row_language(row, channel_language=channel_language)
    if code is None:
        return default_when_unknown
    return is_english_language(code)


def detect_channel_language(rows: Iterable[dict[str, Any]]) -> str | None:
    """Majority language across a channel's videos (explicit tags + text detection)."""
    rows = list(rows)
    if not rows:
        return None

    votes: Counter[str] = Counter()
    channel_name = next((_as_text(row.get("channel")) for row in rows if _as_text(row.get("channel"))), "")
    name_lang = detect_text_language(channel_name) if channel_name else None
    if name_lang and not is_english_language(name_lang):
        # Non-English channel names are a strong prior but still need video votes.
        votes[name_lang] += 2

    for row in rows:
        explicit = is_explicit_english(row.get("language"))
        if explicit is True:
            votes[_ENGLISH_PRIMARY] += 2
            continue
        if explicit is False:
            tag = normalize_language_tag(row.get("language"))
            if tag:
                votes[tag] += 2
            continue
        combined = combine_detect_text(row.get("title"), row.get("ocr_text"))
        detected = detect_text_language(combined)
        if detected:
            votes[detected] += 1

    if not votes:
        return None
    lang, count = votes.most_common(1)[0]
    total = sum(votes.values())
    # Require a clear majority so mixed channels are not flipped by one noisy title.
    if count * 2 <= total and len(votes) > 1:
        return None
    return lang


def is_english_channel(rows: Iterable[dict[str, Any]], *, default_when_unknown: bool = True) -> bool:
    code = detect_channel_language(rows)
    if code is None:
        return default_when_unknown
    return is_english_language(code)


def annotate_detected_english(row: dict[str, Any], *, channel_language: str | None = None) -> dict[str, Any]:
    """Copy a row and set language='en' when confidently English and language was missing."""
    video = dict(row)
    if normalize_language_tag(video.get("language")):
        return video
    code = detect_row_language(video, channel_language=channel_language, use_channel_fallback=True)
    if is_english_language(code):
        # Only write en when detection was confident without relying solely on unknown default.
        combined = combine_detect_text(video.get("title"), video.get("ocr_text"), video.get("channel"))
        direct = detect_text_language(combined)
        if is_english_language(direct) or (
            channel_language == _ENGLISH_PRIMARY and is_short_or_ambiguous(_as_text(video.get("title")))
        ):
            video["language"] = _ENGLISH_PRIMARY
    return video


def _bare_handle_key(value: Any) -> str | None:
    """Accept an already-normalized handle key (no ``@``, no spaces)."""
    text = _as_text(value)
    if not text or text.startswith("@") or " " in text:
        return None
    if not HANDLE_BODY_RE.fullmatch(text):
        return None
    return text.lower()


def favorite_handle_keys(entries: Iterable[str]) -> set[str]:
    """Handle keys from ``@handle`` lines and channel URLs that contain one.

    Display names are not included, including a single word such as ``GEN``.
    A shared channel name must not mark every channel with that name as a favorite.
    """
    keys: set[str] = set()
    for entry in entries:
        key = handle_key(entry)
        if key:
            keys.add(key)
    return keys


def favorite_name_keys(entries: Iterable[str]) -> set[str]:
    """Backward-compatible name. Returns handle keys, not display names."""
    return favorite_handle_keys(entries)


def is_favorite_channel(
    *,
    channel_id: str | None,
    channel_name: str | None = None,
    channel_handle: str | None = None,
    favorite_ids: set[str] | None = None,
    favorite_names: set[str] | None = None,
    favorite_handles: set[str] | None = None,
) -> bool:
    """True when the channel ID or @handle is a favorite.

    ``channel_name`` is ignored. Display names are not identifiers.
    ``favorite_names`` only contributes values that are already ``@handles``
    or handle URLs.
    """
    del channel_name
    if channel_id and favorite_ids and channel_id in favorite_ids:
        return True
    keys: set[str] = set()
    for value in favorite_handles or ():
        key = handle_key(value) or _bare_handle_key(value)
        if key:
            keys.add(key)
    for value in favorite_names or ():
        key = handle_key(value)
        if key:
            keys.add(key)
    row_key = handle_key(channel_handle)
    return bool(row_key and row_key in keys)


def _first_handle(rows: list[dict[str, Any]]) -> str | None:
    for row in rows:
        handle = normalize_handle(row.get("channel_handle"))
        if handle:
            return handle
    return None


def filter_english_videos(
    videos: list[dict[str, Any]],
    existing_channel: list[dict[str, Any]] | None = None,
    *,
    favorite_ids: set[str] | None = None,
    favorite_names: set[str] | None = None,
    favorite_handles: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Keep English videos; always keep every upload from favorite channels.

    A channel is a favorite by channel ID or @handle, not by display name.
    Intended for RSS / add-thumbnails before download or caption spend.
    """
    if not videos:
        return []
    existing_channel = list(existing_channel or [])
    channel_id = videos[0].get("channel_id")
    channel_name = next((row.get("channel") for row in videos if row.get("channel")), "") or next(
        (row.get("channel") for row in existing_channel if row.get("channel")),
        "",
    )
    channel_handle = _first_handle(videos) or _first_handle(existing_channel)
    if is_favorite_channel(
        channel_id=channel_id,
        channel_name=channel_name,
        channel_handle=channel_handle,
        favorite_ids=favorite_ids,
        favorite_names=favorite_names,
        favorite_handles=favorite_handles,
    ):
        channel_lang = detect_channel_language(existing_channel + videos)
        return [annotate_detected_english(video, channel_language=channel_lang) for video in videos]

    context = existing_channel + videos
    if existing_channel and not is_english_channel(existing_channel, default_when_unknown=True):
        return []
    if not is_english_channel(context, default_when_unknown=True):
        return []

    channel_lang = detect_channel_language(context) or _ENGLISH_PRIMARY
    kept: list[dict[str, Any]] = []
    for video in videos:
        if not is_english_row(video, channel_language=channel_lang, default_when_unknown=True):
            continue
        kept.append(annotate_detected_english(video, channel_language=channel_lang))
    return kept
