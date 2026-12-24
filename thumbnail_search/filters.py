from __future__ import annotations

from typing import Any

from thumbnail_search.tag_config import curiosity_slugs, parse_filter_slugs, scroll_stopper_slugs


def _as_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int | None:
    number = _as_float(value)
    return None if number is None else int(number)


def apply_filters(rows: list[dict[str, Any]], filters: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not filters:
        return rows
    filtered: list[dict[str, Any]] = []
    min_outlier = _as_float(filters.get("min_outlier"))
    max_outlier = _as_float(filters.get("max_outlier"))
    min_views = _as_int(filters.get("min_views"))
    max_views = _as_int(filters.get("max_views"))
    min_subscribers = _as_int(filters.get("min_subscribers"))
    max_subscribers = _as_int(filters.get("max_subscribers"))
    published_after = str(filters.get("published_after") or "").replace("-", "")
    published_before = str(filters.get("published_before") or "").replace("-", "")
    min_duration = _as_int(filters.get("min_duration"))
    max_duration = _as_int(filters.get("max_duration"))
    language = str(filters.get("language") or "").strip().lower()
    curiosity_needed = parse_filter_slugs(
        filters.get("curiosity_type"), curiosity_slugs(), "curiosity_type"
    )
    stopper_needed = parse_filter_slugs(
        filters.get("scroll_stopper"), scroll_stopper_slugs(), "scroll_stopper"
    )

    for row in rows:
        outlier = row.get("outlier_score")
        views = row.get("views")
        subscribers = row.get("subscriber_count")
        published = str(row.get("upload_date") or "")
        duration = row.get("duration")
        row_language = str(row.get("language") or "").lower()

        if min_outlier is not None and (outlier is None or float(outlier) < min_outlier):
            continue
        if max_outlier is not None and (outlier is None or float(outlier) > max_outlier):
            continue
        if min_views is not None and (views is None or int(views) < min_views):
            continue
        if max_views is not None and (views is None or int(views) > max_views):
            continue
        if min_subscribers is not None and (subscribers is None or int(subscribers) < min_subscribers):
            continue
        if max_subscribers is not None and (subscribers is None or int(subscribers) > max_subscribers):
            continue
        if published_after and (not published or published < published_after):
            continue
        if published_before and (not published or published > published_before):
            continue
        if min_duration is not None and (duration is None or int(duration) < min_duration):
            continue
        if max_duration is not None and (duration is None or int(duration) > max_duration):
            continue
        if language and not row_language.startswith(language):
            continue
        row_curiosity = {str(item) for item in (row.get("curiosity_types") or [])}
        row_stoppers = {str(item) for item in (row.get("scroll_stoppers") or [])}
        if curiosity_needed and row_curiosity.isdisjoint(curiosity_needed):
            continue
        if stopper_needed and row_stoppers.isdisjoint(stopper_needed):
            continue
        filtered.append(row)
    return filtered


def apply_sort(rows: list[dict[str, Any]], sort: str | None) -> list[dict[str, Any]]:
    chosen = (sort or "match").strip().lower()
    if chosen in {"outlier", "outlier_score"}:
        return sorted(
            rows,
            key=lambda row: (
                -(float(row["outlier_score"]) if row.get("outlier_score") is not None else -1.0),
                row["video_id"],
            ),
        )
    return sorted(rows, key=lambda row: (-float(row.get("score") or 0.0), row["video_id"]))
