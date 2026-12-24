from __future__ import annotations

import json
from typing import Any

import lancedb
import numpy as np
import pyarrow as pa

from thumbnail_search import config
from thumbnail_search.config import EMBED_DIM, TABLE_NAME, ensure_data_dirs
from thumbnail_search.synonyms import expanded_query_string

SCHEMA = pa.schema(
    [
        pa.field("video_id", pa.string()),
        pa.field("title", pa.string()),
        pa.field("channel", pa.string()),
        pa.field("channel_id", pa.string()),
        pa.field("thumbnail_url", pa.string()),
        pa.field("views", pa.int64()),
        pa.field("upload_date", pa.string()),
        pa.field("duration", pa.int64()),
        pa.field("language", pa.string()),
        pa.field("category", pa.string()),
        pa.field("subscriber_count", pa.int64()),
        pa.field("ocr_text", pa.string()),
        pa.field("caption", pa.string()),
        pa.field("labels", pa.list_(pa.string())),
        pa.field("labels_text", pa.string()),
        pa.field("curiosity_types", pa.list_(pa.string())),
        pa.field("scroll_stoppers", pa.list_(pa.string())),
        pa.field("search_text", pa.string()),
        pa.field("outlier_score", pa.float32()),
        pa.field("source", pa.string()),
        pa.field("embedding", pa.list_(pa.float32(), EMBED_DIM)),
    ]
)

PUBLIC_COLUMNS = [
    "video_id",
    "title",
    "channel",
    "channel_id",
    "thumbnail_url",
    "views",
    "upload_date",
    "duration",
    "language",
    "category",
    "subscriber_count",
    "ocr_text",
    "caption",
    "labels",
    "labels_text",
    "curiosity_types",
    "scroll_stoppers",
    "search_text",
    "outlier_score",
    "source",
]


def connect():
    ensure_data_dirs()
    return lancedb.connect(str(config.LANCEDB_DIR))


def table_exists(db=None) -> bool:
    db = db or connect()
    return TABLE_NAME in db.table_names()


def open_table(db=None):
    db = db or connect()
    if not table_exists(db):
        raise RuntimeError(
            f"LanceDB table '{TABLE_NAME}' was not found in {config.LANCEDB_DIR}. Run the indexer first."
        )
    return db.open_table(TABLE_NAME)


def labels_to_text(labels: Any) -> str:
    if not labels:
        return ""
    if isinstance(labels, str):
        return labels
    return ", ".join(str(item) for item in labels if item)


def build_search_text(record: dict[str, Any]) -> str:
    parts = [
        record.get("title") or "",
        record.get("ocr_text") or "",
        record.get("caption") or "",
        labels_to_text(record.get("labels") or record.get("labels_text")),
    ]
    return " ".join(part for part in parts if part).strip()


def prepare_record(record: dict[str, Any]) -> dict[str, Any]:
    labels = record.get("labels") or []
    if isinstance(labels, str):
        try:
            parsed = json.loads(labels)
            labels = parsed if isinstance(parsed, list) else [labels]
        except json.JSONDecodeError:
            labels = [part.strip() for part in labels.split(",") if part.strip()]
    prepared = dict(record)
    prepared["caption"] = record.get("caption") or ""
    prepared["labels"] = list(labels)
    prepared["labels_text"] = labels_to_text(labels)
    prepared["curiosity_types"] = _as_slug_list(record.get("curiosity_types"))
    prepared["scroll_stoppers"] = _as_slug_list(record.get("scroll_stoppers"))
    prepared["ocr_text"] = record.get("ocr_text") or ""
    prepared["search_text"] = record.get("search_text") or build_search_text(prepared)
    return prepared


def _as_slug_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            value = parsed if isinstance(parsed, list) else [value]
        except json.JSONDecodeError:
            value = [part.strip() for part in value.split(",") if part.strip()]
    return [str(item) for item in value if str(item).strip()]


def _records_to_table(records: list[dict[str, Any]]) -> pa.Table:
    prepared = [prepare_record(record) for record in records]
    columns: dict[str, list[Any]] = {name: [] for name in SCHEMA.names}
    for record in prepared:
        for name in SCHEMA.names:
            columns[name].append(record.get(name))
    arrays = [pa.array(columns[field.name], type=field.type) for field in SCHEMA]
    return pa.Table.from_arrays(arrays, schema=SCHEMA)


def write_records(records: list[dict[str, Any]], overwrite: bool = False):
    db = connect()
    payload = _records_to_table(records)
    if overwrite or not table_exists(db):
        table = db.create_table(TABLE_NAME, data=payload, mode="overwrite")
    else:
        table = db.open_table(TABLE_NAME)
        table.add(payload)
    rebuild_fts(table)
    return table


def _column_names(table) -> set[str]:
    schema = table.schema
    return {field.name for field in schema}


def ensure_search_fields(table=None):
    """Add caption/label/search_text columns by rewriting the table once."""
    db = connect()
    table = table or db.open_table(TABLE_NAME)
    names = _column_names(table)
    required = {"caption", "labels", "labels_text", "search_text", "curiosity_types", "scroll_stoppers"}
    if required.issubset(names):
        sample = table.search().select(["search_text"]).limit(1).to_list()
        if sample and sample[0].get("search_text"):
            return table

    rows = table.search().limit(table.count_rows()).to_list()
    rebuilt = []
    for row in rows:
        record = dict(row)
        record.pop("_distance", None)
        record.pop("_score", None)
        rebuilt.append(prepare_record(record))
    new_table = db.create_table(TABLE_NAME, data=_records_to_table(rebuilt), mode="overwrite")
    rebuild_fts(new_table)
    return new_table


def rebuild_fts(table) -> None:
    field = "search_text" if "search_text" in _column_names(table) else "ocr_text"
    try:
        from lancedb.index import FTS

        table.create_index(field, config=FTS(), replace=True)
        try:
            table.wait_for_index([f"{field}_idx"])
        except Exception:
            pass
    except Exception:
        table.create_fts_index(field, replace=True)


def existing_video_ids(table=None) -> set[str]:
    if table is None:
        if not table_exists():
            return set()
        table = open_table()
    rows = table.search().select(["video_id"]).limit(table.count_rows()).to_list()
    return {row["video_id"] for row in rows}


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    labels = item.get("labels")
    if labels is None:
        text = item.get("labels_text") or ""
        item["labels"] = [part.strip() for part in str(text).split(",") if part.strip()]
    elif not isinstance(labels, list):
        item["labels"] = [str(labels)]
    item["caption"] = item.get("caption") or ""
    item["ocr_text"] = item.get("ocr_text") or ""
    item["curiosity_types"] = _as_slug_list(item.get("curiosity_types"))
    item["scroll_stoppers"] = _as_slug_list(item.get("scroll_stoppers"))
    return item


def fetch_video(video_id: str, include_embedding: bool = False) -> dict[str, Any] | None:
    table = open_table()
    columns = [name for name in PUBLIC_COLUMNS if name in _column_names(table)]
    if include_embedding:
        columns = columns + ["embedding"]
    safe_id = video_id.replace("'", "''")
    rows = (
        table.search()
        .where(f"video_id = '{safe_id}'", prefilter=True)
        .select(columns)
        .limit(1)
        .to_list()
    )
    return _normalize_row(rows[0]) if rows else None


def fetch_channel_videos(channel_id: str) -> list[dict[str, Any]]:
    table = open_table()
    columns = [name for name in PUBLIC_COLUMNS if name in _column_names(table)]
    safe_id = channel_id.replace("'", "''")
    rows = (
        table.search()
        .where(f"channel_id = '{safe_id}'", prefilter=True)
        .select(columns)
        .limit(table.count_rows())
        .to_list()
    )
    return [_normalize_row(row) for row in rows]


def fetch_videos(video_ids: list[str]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for video_id in video_ids:
        row = fetch_video(video_id)
        if row:
            found[video_id] = row
    return found


def update_caption(
    video_id: str,
    caption: str,
    labels: list[str],
    curiosity_types: list[str] | None = None,
    scroll_stoppers: list[str] | None = None,
) -> None:
    table = open_table()
    row = fetch_video(video_id) or {"video_id": video_id, "caption": caption, "labels": labels}
    row["caption"] = caption
    row["labels"] = labels
    curiosity = list(curiosity_types or [])
    stoppers = list(scroll_stoppers or [])
    row["curiosity_types"] = curiosity
    row["scroll_stoppers"] = stoppers
    table.update(
        where=f"video_id = '{video_id.replace(chr(39), chr(39)+chr(39))}'",
        values={
            "caption": caption,
            "labels": labels,
            "labels_text": labels_to_text(labels),
            "curiosity_types": curiosity,
            "scroll_stoppers": stoppers,
            "search_text": build_search_text(row),
        },
    )


def update_outlier_scores(scores: dict[str, float | None]) -> None:
    table = open_table()
    for video_id, score in scores.items():
        table.update(
            where=f"video_id = '{video_id}'",
            values={"outlier_score": None if score is None else float(score)},
        )


def vector_search(query_vector: np.ndarray, limit: int) -> list[dict[str, Any]]:
    table = open_table()
    columns = [name for name in PUBLIC_COLUMNS if name in _column_names(table)]
    rows = (
        table.search(query_vector.tolist(), vector_column_name="embedding")
        .metric("cosine")
        .select(columns + ["embedding"])
        .limit(limit)
        .to_list()
    )
    hits = []
    for row in rows:
        item = _normalize_row(row)
        item["image_score"] = cosine_similarity(query_vector, row.get("embedding"))
        item.pop("embedding", None)
        hits.append(item)
    return hits


def text_search(query: str, limit: int) -> list[dict[str, Any]]:
    table = open_table()
    columns = [name for name in PUBLIC_COLUMNS if name in _column_names(table)]
    field = "search_text" if "search_text" in _column_names(table) else "ocr_text"
    queries = []
    for item in [query, *expanded_query_string(query).split("  ")]:
        cleaned = item.strip()
        if cleaned and cleaned not in queries:
            queries.append(cleaned)
    from thumbnail_search.synonyms import expand_query

    for item in expand_query(query):
        if item not in queries:
            queries.append(item)

    hits: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _fts(text: str, operator: str) -> list[dict[str, Any]]:
        try:
            return (
                table.search(text, query_type="fts", fts_columns=field, operator=operator)
                .select(columns)
                .limit(limit)
                .to_list()
            )
        except Exception:
            return []

    for text in queries:
        rows = _fts(text, "AND")
        if len(rows) < 3:
            rows = rows + _fts(text, "OR")
        for row in rows:
            item = _normalize_row(row)
            if item["video_id"] in seen:
                continue
            item["text_score"] = float(row.get("_score") or row.get("score") or 0.0)
            hits.append(item)
            seen.add(item["video_id"])
            if len(hits) >= limit:
                return hits[:limit]
    for text in queries:
        for extra in substring_text_search(text, limit):
            if extra["video_id"] not in seen:
                hits.append(extra)
                seen.add(extra["video_id"])
            if len(hits) >= limit:
                return hits[:limit]
    return hits[:limit]


def substring_text_search(query: str, limit: int) -> list[dict[str, Any]]:
    table = open_table()
    columns = [name for name in PUBLIC_COLUMNS if name in _column_names(table)]
    needle = query.replace("'", "''").lower()
    if not needle:
        return []
    clauses = [f"lower(ocr_text) LIKE '%{needle}%'", f"lower(title) LIKE '%{needle}%'"]
    names = _column_names(table)
    if "caption" in names:
        clauses.append(f"lower(caption) LIKE '%{needle}%'")
    if "labels_text" in names:
        clauses.append(f"lower(labels_text) LIKE '%{needle}%'")
    if "search_text" in names:
        clauses.append(f"lower(search_text) LIKE '%{needle}%'")
    rows = (
        table.search()
        .where(" OR ".join(clauses), prefilter=True)
        .select(columns)
        .limit(limit)
        .to_list()
    )
    hits = []
    for row in rows:
        item = _normalize_row(row)
        item["text_score"] = 1.0
        hits.append(item)
    return hits


def cosine_similarity(query_vector: np.ndarray, embedding: Any) -> float:
    if embedding is None:
        return 0.0
    vector = np.asarray(embedding, dtype=np.float32)
    denom = float(np.linalg.norm(query_vector) * np.linalg.norm(vector))
    if denom == 0:
        return 0.0
    return float(np.dot(query_vector, vector) / denom)


def stats() -> dict[str, Any]:
    if not table_exists():
        return {"thumbnails": 0, "channels": 0}
    table = open_table()
    rows = table.search().select(["channel_id"]).limit(table.count_rows()).to_list()
    channels = {row["channel_id"] for row in rows}
    captioned = 0
    if "caption" in _column_names(table):
        caption_rows = table.search().select(["caption"]).limit(table.count_rows()).to_list()
        captioned = sum(1 for row in caption_rows if row.get("caption"))
    tagged = 0
    if "curiosity_types" in _column_names(table) or "scroll_stoppers" in _column_names(table):
        tag_rows = (
            table.search()
            .select([name for name in ("curiosity_types", "scroll_stoppers") if name in _column_names(table)])
            .limit(table.count_rows())
            .to_list()
        )
        tagged = sum(1 for row in tag_rows if row.get("curiosity_types") or row.get("scroll_stoppers"))
    return {
        "thumbnails": table.count_rows(),
        "channels": len(channels),
        "captioned": captioned,
        "tagged": tagged,
    }
