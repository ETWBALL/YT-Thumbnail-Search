"""Query operators for thumbnail search.

General-purpose syntax, independent of any one topic or channel:

    shocked face                 free text (visual + text hybrid search)
    "$1M"                        exact phrase that must appear in OCR text
    ocr:free                     term that must appear in OCR text
    ocr:"before after"           exact OCR phrase
    title:challenge              term that must appear in the video title
    channel:"Some Channel"       channel name, @handle, or channel_id must match
    caption:split                term that must appear in the caption
    label:money                  term that must appear in the labels
    type:story                   curiosity-type filter
    stopper:face                 scroll-stopper filter
    -face  -"exact phrase"       exclude rows matching the term/phrase

Unknown ``field:value`` tokens are treated as free text so ordinary
queries containing a colon keep working.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

FIELD_ALIASES = {
    "ocr": "ocr",
    "text": "ocr",
    "title": "title",
    "channel": "channel",
    "caption": "caption",
    "label": "label",
    "labels": "label",
}
FILTER_FIELDS = {"type": "curiosity_type", "stopper": "scroll_stopper"}
_TOKEN_RE = re.compile(r'(-)?(?:([A-Za-z_]+):)?(?:"([^"]+)"|(\S+))')


def normalize_for_match(value: Any) -> str:
    text = str(value or "").lower()
    text = re.sub(r"[^a-z0-9$%+]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


@dataclass
class ParsedQuery:
    raw: str
    text: str = ""
    exact_phrases: list[str] = field(default_factory=list)
    field_terms: dict[str, list[str]] = field(default_factory=dict)
    exclude_terms: list[str] = field(default_factory=list)
    filters: dict[str, Any] = field(default_factory=dict)

    @property
    def search_text(self) -> str:
        """Text used for embedding/FTS candidate retrieval."""
        parts = [self.text, *self.exact_phrases]
        for terms in self.field_terms.values():
            parts.extend(terms)
        return " ".join(part for part in parts if part).strip()

    @property
    def has_constraints(self) -> bool:
        return bool(self.exact_phrases or self.field_terms or self.exclude_terms)


def parse_query(raw: str) -> ParsedQuery:
    parsed = ParsedQuery(raw=(raw or "").strip())
    free: list[str] = []
    for match in _TOKEN_RE.finditer(parsed.raw):
        negated, field_name, quoted, bare = match.groups()
        value = (quoted if quoted is not None else bare or "").strip()
        if not value:
            continue
        key = (field_name or "").lower()
        if negated:
            parsed.exclude_terms.append(value)
            continue
        if key in FILTER_FIELDS:
            filter_key = FILTER_FIELDS[key]
            slug = value.strip().lower().replace(" ", "_").replace("-", "_")
            existing = parsed.filters.get(filter_key)
            parsed.filters[filter_key] = f"{existing},{slug}" if existing else slug
            continue
        if key in FIELD_ALIASES:
            parsed.field_terms.setdefault(FIELD_ALIASES[key], []).append(value)
            continue
        if quoted is not None and not key:
            parsed.exact_phrases.append(value)
            continue
        # Unknown field or plain token: keep the original token as free text.
        free.append(match.group(0))
    parsed.text = " ".join(free).strip()
    return parsed


def _row_field_text(row: dict[str, Any], field_name: str) -> str:
    if field_name == "ocr":
        return str(row.get("ocr_text") or "")
    if field_name == "title":
        return str(row.get("title") or "")
    if field_name == "channel":
        return f"{row.get('channel') or ''} {row.get('channel_id') or ''} {row.get('channel_handle') or ''}"
    if field_name == "caption":
        return str(row.get("caption") or "")
    if field_name == "label":
        labels = row.get("labels") or []
        if isinstance(labels, list):
            return " ".join(str(item) for item in labels)
        return str(labels)
    return ""


def _contains(haystack: str, needle: str) -> bool:
    normalized_haystack = f" {normalize_for_match(haystack)} "
    normalized_needle = normalize_for_match(needle)
    if not normalized_needle:
        return True
    return f" {normalized_needle} " in normalized_haystack or normalized_needle in normalize_for_match(haystack)


def row_matches_query(row: dict[str, Any], parsed: ParsedQuery) -> bool:
    for phrase in parsed.exact_phrases:
        if not _contains(_row_field_text(row, "ocr"), phrase):
            return False
    for field_name, terms in parsed.field_terms.items():
        haystack = _row_field_text(row, field_name)
        if any(not _contains(haystack, term) for term in terms):
            return False
    if parsed.exclude_terms:
        combined = " ".join(
            _row_field_text(row, name) for name in ("ocr", "title", "caption", "label")
        )
        if any(_contains(combined, term) for term in parsed.exclude_terms):
            return False
    return True


def apply_query_constraints(
    rows: list[dict[str, Any]], parsed: ParsedQuery
) -> list[dict[str, Any]]:
    if not parsed.has_constraints:
        return rows
    return [row for row in rows if row_matches_query(row, parsed)]


def merge_parsed_filters(
    filters: dict[str, Any] | None, parsed: ParsedQuery
) -> dict[str, Any] | None:
    if not parsed.filters:
        return filters
    merged = dict(filters or {})
    for key, value in parsed.filters.items():
        existing = merged.get(key)
        if existing:
            values = [item.strip() for item in str(existing).split(",") if item.strip()]
            for item in str(value).split(","):
                if item and item not in values:
                    values.append(item)
            merged[key] = ",".join(values)
        else:
            merged[key] = value
    return merged
