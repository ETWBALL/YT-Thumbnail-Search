from __future__ import annotations

import re

SYNONYM_GROUPS = [
    ["before/after", "before and after", "before after", "transformation", "split", "before/after split"],
    ["shocked face", "surprised face", "shocked", "surprise"],
    ["text overlay", "thumbnail text", "printed text", "caption text"],
    ["comparison", "versus", "vs", "side by side"],
    ["money", "cash", "dollars", "rich"],
    ["chart", "graph", "analytics"],
    ["arrow", "arrows", "pointing"],
    ["black cat", "black kitten"],
]


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def expand_query(query: str) -> list[str]:
    """Return the original query plus synonym variants for text search."""
    original = query.strip()
    if not original:
        return []
    variants = [original]
    normalized = _normalize(original)
    for group in SYNONYM_GROUPS:
        normalized_group = [_normalize(item) for item in group]
        if any(term in normalized or normalized in term for term in normalized_group):
            for item in group:
                if item not in variants:
                    variants.append(item)
    return variants


def expanded_query_string(query: str) -> str:
    return " ".join(expand_query(query))
