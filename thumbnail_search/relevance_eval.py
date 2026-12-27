"""Relevance evaluation for thumbnail search.

A golden set is a JSON file of general queries with judged video IDs:

    {
      "queries": [
        {
          "query": "shocked face pointing at chart",
          "sort": "match",
          "filters": {"min_outlier": 2},
          "relevant": ["video_id", "..."],
          "irrelevant": ["video_id", "..."]
        }
      ]
    }

Judgments come from the click/save feedback log the UI exports, or by
hand. Queries without judgments are reported as unjudged and skipped in
the averages, so the file can grow query by query.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Callable

DEFAULT_EVAL_PATH = Path(__file__).resolve().parent.parent / "evals" / "relevance.json"


def precision_at_k(ranked_ids: list[str], relevant: set[str], k: int) -> float:
    if k <= 0:
        return 0.0
    top = ranked_ids[:k]
    return sum(1 for video_id in top if video_id in relevant) / k


def recall_at_k(ranked_ids: list[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 0.0
    top = set(ranked_ids[:k])
    return len(top & relevant) / len(relevant)


def ndcg_at_k(ranked_ids: list[str], relevant: set[str], k: int) -> float:
    if not relevant or k <= 0:
        return 0.0
    dcg = sum(
        1.0 / math.log2(rank + 2)
        for rank, video_id in enumerate(ranked_ids[:k])
        if video_id in relevant
    )
    ideal = sum(1.0 / math.log2(rank + 2) for rank in range(min(k, len(relevant))))
    return dcg / ideal if ideal else 0.0


def reciprocal_rank(ranked_ids: list[str], relevant: set[str]) -> float:
    for rank, video_id in enumerate(ranked_ids, start=1):
        if video_id in relevant:
            return 1.0 / rank
    return 0.0


def load_eval_set(path: Path | str | None = None) -> list[dict[str, Any]]:
    eval_path = Path(path) if path else DEFAULT_EVAL_PATH
    payload = json.loads(eval_path.read_text())
    queries = payload.get("queries") if isinstance(payload, dict) else payload
    return list(queries or [])


def evaluate(
    queries: list[dict[str, Any]],
    search_fn: Callable[..., dict[str, Any]],
    *,
    k: int = 36,
) -> dict[str, Any]:
    """Run each judged query through search_fn and average the metrics."""
    per_query: list[dict[str, Any]] = []
    unjudged: list[str] = []
    for entry in queries:
        query = str(entry.get("query") or "").strip()
        relevant = {str(item) for item in entry.get("relevant") or []}
        if not query or not relevant:
            if query:
                unjudged.append(query)
            continue
        payload = search_fn(
            query,
            limit=min(k, 48),
            sort=entry.get("sort"),
            rerank=entry.get("rerank", False),
            filters=entry.get("filters"),
        )
        ranked_ids = [row["video_id"] for row in payload.get("results") or []]
        per_query.append(
            {
                "query": query,
                "precision_at_k": round(precision_at_k(ranked_ids, relevant, k), 4),
                "recall_at_k": round(recall_at_k(ranked_ids, relevant, k), 4),
                "ndcg_at_k": round(ndcg_at_k(ranked_ids, relevant, k), 4),
                "reciprocal_rank": round(reciprocal_rank(ranked_ids, relevant), 4),
                "judged_relevant": len(relevant),
                "returned": len(ranked_ids),
            }
        )

    def average(key: str) -> float | None:
        if not per_query:
            return None
        return round(sum(row[key] for row in per_query) / len(per_query), 4)

    return {
        "k": k,
        "judged_queries": len(per_query),
        "unjudged_queries": unjudged,
        "precision_at_k": average("precision_at_k"),
        "recall_at_k": average("recall_at_k"),
        "ndcg_at_k": average("ndcg_at_k"),
        "mrr": average("reciprocal_rank"),
        "per_query": per_query,
    }
