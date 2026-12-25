from __future__ import annotations

import re
from typing import Any

from thumbnail_search.config import EXACT_TEXT_BOOST, RRF_K, TOKEN_TEXT_BOOST
from thumbnail_search.synonyms import expand_query

TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)


def normalize_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", value).strip().lower()


def query_tokens(query: str) -> list[str]:
    tokens: list[str] = []
    for token in TOKEN_RE.findall(query):
        lowered = token.lower()
        if len(lowered) > 1 and lowered not in tokens:
            tokens.append(lowered)
    return tokens


def exact_text_match(ocr_text: str | None, query: str) -> bool:
    haystack = normalize_text(ocr_text)
    if not haystack:
        return False
    compact_haystack = haystack.replace(" ", "")
    for variant in expand_query(query) or [query]:
        needle = normalize_text(variant)
        if not needle:
            continue
        if needle in haystack:
            return True
        compact_needle = needle.replace(" ", "")
        if compact_needle and compact_needle in compact_haystack:
            return True
    return False


def token_text_match(text: str | None, query: str) -> bool:
    haystack = normalize_text(text)
    tokens = query_tokens(query)
    if not haystack or not tokens:
        return False
    return all(token in haystack for token in tokens)


def field_matches(text: str | None, query: str) -> bool:
    return exact_text_match(text, query) or token_text_match(text, query)


def matched_ocr_terms(ocr_text: str | None, query: str) -> list[str]:
    if not ocr_text:
        return []
    ocr_tokens = TOKEN_RE.findall(ocr_text)
    wanted = set(query_tokens(query))
    matched: list[str] = []
    for token in ocr_tokens:
        if token.lower() in wanted and token not in matched:
            matched.append(token)
    if not matched and exact_text_match(ocr_text, query):
        compact_query = normalize_text(query).replace(" ", "")
        for token in ocr_tokens:
            if token.lower().replace(" ", "") in compact_query or compact_query in token.lower().replace(" ", ""):
                if token not in matched:
                    matched.append(token)
    return matched


def cosine_from_distance(distance: float | None) -> float:
    if distance is None:
        return 0.0
    return max(-1.0, min(1.0, 1.0 - float(distance)))


def _rrf(rank: int) -> float:
    return 1.0 / (RRF_K + rank)


def annotate_match(row: dict[str, Any], query: str, from_image: bool) -> dict[str, Any]:
    reasons: list[str] = []
    if from_image:
        reasons.append("image")
    if field_matches(row.get("ocr_text"), query) or row.get("from_ocr"):
        reasons.append("ocr")
    if field_matches(row.get("caption"), query) or row.get("from_caption"):
        reasons.append("caption")
    labels = row.get("labels") or []
    label_text = " ".join(labels) if isinstance(labels, list) else str(labels)
    if field_matches(label_text, query) or field_matches(row.get("labels_text"), query) or row.get("from_label"):
        reasons.append("label")
    if field_matches(row.get("title"), query) or row.get("from_title"):
        reasons.append("title")

    text_reasons = [reason for reason in reasons if reason != "image"]
    if "image" in reasons and text_reasons:
        match = "both"
        match_source = "both"
    elif text_reasons:
        match = "text"
        match_source = "text"
    else:
        match = "visual"
        match_source = "image"
        if "image" not in reasons:
            reasons.append("image")

    row["match_reasons"] = reasons
    row["matched_terms"] = matched_ocr_terms(row.get("ocr_text"), query)
    row["match"] = match
    row["match_source"] = match_source
    row["exact_text_match"] = exact_text_match(row.get("ocr_text"), query)
    return row


def merge_hybrid_results(
    query: str,
    image_hits: list[dict[str, Any]],
    text_hits: list[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}

    for rank, hit in enumerate(image_hits, start=1):
        video_id = hit["video_id"]
        row = dict(hit)
        row["image_score"] = float(hit.get("image_score") or 0.0)
        row["text_score"] = float(hit.get("text_score") or 0.0)
        row["from_image"] = True
        row["rrf_score"] = _rrf(rank)
        merged[video_id] = row

    max_text = max((float(hit.get("text_score") or 0.0) for hit in text_hits), default=0.0)
    for rank, hit in enumerate(text_hits, start=1):
        video_id = hit["video_id"]
        raw_text = float(hit.get("text_score") or 0.0)
        text_score = (raw_text / max_text) if max_text else 0.0
        if video_id in merged:
            merged[video_id]["from_text"] = True
            merged[video_id]["text_score"] = max(merged[video_id]["text_score"], text_score)
            merged[video_id]["rrf_score"] = float(merged[video_id].get("rrf_score") or 0.0) + _rrf(rank)
            for key in ("ocr_text", "caption", "labels", "labels_text", "title"):
                if not merged[video_id].get(key) and hit.get(key):
                    merged[video_id][key] = hit.get(key)
        else:
            row = dict(hit)
            row["image_score"] = float(hit.get("image_score") or 0.0)
            row["text_score"] = text_score
            row["from_image"] = False
            row["from_text"] = True
            row["rrf_score"] = _rrf(rank)
            merged[video_id] = row

    ranked: list[dict[str, Any]] = []
    for row in merged.values():
        annotate_match(row, query, bool(row.get("from_image")))
        score = float(row.get("rrf_score") or 0.0)
        if row.get("exact_text_match"):
            score += EXACT_TEXT_BOOST
        elif token_text_match(row.get("ocr_text"), query):
            score += TOKEN_TEXT_BOOST
        if token_text_match(row.get("title"), query) or exact_text_match(row.get("title"), query):
            score += TOKEN_TEXT_BOOST
        if token_text_match(row.get("caption"), query) or token_text_match(row.get("labels_text"), query):
            score += TOKEN_TEXT_BOOST
        row["score"] = score
        ranked.append(row)

    ranked.sort(key=lambda item: (-float(item["score"]), item["video_id"]))
    return ranked[:limit]


def diversify_channels(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Round-robin channels so one channel does not fill the top of the grid."""
    buckets: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for row in rows:
        channel_id = row.get("channel_id") or row.get("channel") or ""
        if channel_id not in buckets:
            buckets[channel_id] = []
            order.append(channel_id)
        buckets[channel_id].append(row)

    diversified: list[dict[str, Any]] = []
    while any(buckets[channel_id] for channel_id in order):
        for channel_id in order:
            if buckets[channel_id]:
                diversified.append(buckets[channel_id].pop(0))
    return diversified


def dedupe_videos(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for row in rows:
        video_id = row["video_id"]
        if video_id in seen:
            continue
        seen.add(video_id)
        unique.append(row)
    return unique
