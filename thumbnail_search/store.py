from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import lancedb
import numpy as np
import pyarrow as pa

from thumbnail_search import config
from thumbnail_search.config import EMBED_DIM, TABLE_NAME, ensure_data_dirs
from thumbnail_search.filters import filter_clause
from thumbnail_search.shorts import normalize_is_short
from thumbnail_search.handles import normalize_handle
from thumbnail_search.synonyms import expanded_query_string

_DB = None
_TABLE = None
_CONNECT_CALLS = 0
_STATS_CACHE: dict[str, Any] | None = None
_STATS_VERSION: int | None = None
_ROW_COUNT: int | None = None

SCHEMA = pa.schema(
    [
        pa.field("video_id", pa.string()),
        pa.field("title", pa.string()),
        pa.field("channel", pa.string()),
        pa.field("channel_id", pa.string()),
        pa.field("channel_handle", pa.string()),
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
        pa.field("is_short", pa.bool_()),
        pa.field("caption_attempts", pa.int64()),
        pa.field("embedding", pa.list_(pa.float32(), EMBED_DIM)),
    ]
)

PUBLIC_COLUMNS = [
    "video_id",
    "title",
    "channel",
    "channel_id",
    "channel_handle",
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
    "curiosity_types",
    "scroll_stoppers",
    "outlier_score",
    "is_short",
]

# Columns ranking actually needs. search_text/labels_text duplicate
# title+ocr+caption+labels, so pulling them for hundreds of candidates
# from R2 is pure transfer cost, especially at ~2M rows.
CANDIDATE_COLUMNS = PUBLIC_COLUMNS

REQUIRED_SEARCH_FIELDS = {
    "caption",
    "labels",
    "labels_text",
    "search_text",
    "curiosity_types",
    "scroll_stoppers",
}


class StorageConfigError(RuntimeError):
    """Raised when R2 is requested but the settings are incomplete or unreachable."""


def connect_calls() -> int:
    return _CONNECT_CALLS


def reset_connection() -> None:
    global _DB, _TABLE, _STATS_CACHE, _STATS_VERSION, _ROW_COUNT
    _DB = None
    _TABLE = None
    _STATS_CACHE = None
    _STATS_VERSION = None
    _ROW_COUNT = None


def storage_uri() -> str:
    if config.r2_enabled():
        return config.THUMBNAIL_LANCEDB_URI
    return str(config.LANCEDB_DIR)


def validate_storage_config() -> None:
    if not config.r2_enabled():
        return
    required = [
        ("R2_ACCESS_KEY_ID", config.R2_ACCESS_KEY_ID),
        ("R2_SECRET_ACCESS_KEY", config.R2_SECRET_ACCESS_KEY),
    ]
    if not config.THUMBNAIL_S3_ENDPOINT:
        required.insert(0, ("R2_ACCOUNT_ID", config.R2_ACCOUNT_ID))
    missing = [name for name, value in required if not value]
    if missing:
        raise StorageConfigError(
            "THUMBNAIL_LANCEDB_URI is set, but these R2 settings are missing: "
            + ", ".join(missing)
        )
    if not str(config.THUMBNAIL_LANCEDB_URI).startswith("s3://"):
        raise StorageConfigError("THUMBNAIL_LANCEDB_URI must start with s3:// when R2 is enabled")


def storage_options() -> dict[str, str] | None:
    if not config.r2_enabled():
        return None
    validate_storage_config()
    endpoint = config.THUMBNAIL_S3_ENDPOINT or f"https://{config.R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
    options = {
        "aws_access_key_id": config.R2_ACCESS_KEY_ID,
        "aws_secret_access_key": config.R2_SECRET_ACCESS_KEY,
        "aws_endpoint": endpoint,
        "endpoint": endpoint,
        "aws_region": config.R2_REGION,
        "region": config.R2_REGION,
    }
    if config.THUMBNAIL_S3_ALLOW_HTTP or endpoint.startswith("http://"):
        options["allow_http"] = "true"
        options["aws_allow_http"] = "true"
        options["aws_virtual_hosted_style_request"] = "false"
    return options


def _safe_storage_error(exc: Exception) -> StorageConfigError:
    return StorageConfigError(
        "Could not open the LanceDB index in R2. Check THUMBNAIL_LANCEDB_URI and the R2 settings, "
        "and confirm the bucket is reachable."
    )


def connect():
    global _DB, _CONNECT_CALLS
    if _DB is not None:
        return _DB
    validate_storage_config()
    ensure_data_dirs()
    _CONNECT_CALLS += 1
    kwargs: dict[str, Any] = {
        "read_consistency_interval": timedelta(seconds=config.READ_CONSISTENCY_SECONDS),
    }
    options = storage_options()
    if options is not None:
        kwargs["storage_options"] = options
    try:
        db = lancedb.connect(storage_uri(), **kwargs)
        if config.r2_enabled():
            db.list_tables()
    except StorageConfigError:
        _CONNECT_CALLS -= 1
        raise
    except Exception as exc:
        _CONNECT_CALLS -= 1
        if config.r2_enabled():
            raise _safe_storage_error(exc) from None
        raise
    _DB = db
    return _DB


def table_exists(db=None) -> bool:
    db = db or connect()
    names = db.list_tables()
    if hasattr(names, "tables"):
        names = names.tables
    return TABLE_NAME in list(names)


def refresh_table():
    global _TABLE, _STATS_CACHE, _STATS_VERSION, _ROW_COUNT
    db = connect()
    if not table_exists(db):
        _TABLE = None
        raise RuntimeError(
            f"LanceDB table '{TABLE_NAME}' was not found in {storage_uri()}. Run the indexer first."
        )
    _TABLE = db.open_table(TABLE_NAME)
    _STATS_CACHE = None
    _STATS_VERSION = None
    try:
        _ROW_COUNT = int(_TABLE.count_rows())
    except Exception:
        _ROW_COUNT = None
    return _TABLE


def table_version() -> int | None:
    """Best-effort current table version without a remote round trip."""
    try:
        return int(open_table().version)
    except Exception:
        return None


def cached_row_count() -> int | None:
    global _ROW_COUNT
    if _ROW_COUNT is None:
        try:
            _ROW_COUNT = int(open_table().count_rows())
        except Exception:
            return None
    return _ROW_COUNT


def open_table(db=None):
    global _TABLE
    if db is not None:
        if not table_exists(db):
            raise RuntimeError(
                f"LanceDB table '{TABLE_NAME}' was not found in {storage_uri()}. Run the indexer first."
            )
        return db.open_table(TABLE_NAME)
    if _TABLE is None:
        return refresh_table()
    return _TABLE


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
    prepared["is_short"] = normalize_is_short(record.get("is_short"))
    prepared["caption_attempts"] = int(record.get("caption_attempts") or 0)
    prepared["channel_handle"] = normalize_handle(record.get("channel_handle"))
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


def write_records(records: list[dict[str, Any]], overwrite: bool = False, rebuild_indexes: bool = False):
    db = connect()
    payload = _records_to_table(records)
    if overwrite or not table_exists(db):
        table = db.create_table(TABLE_NAME, data=payload, mode="overwrite")
    else:
        table = db.open_table(TABLE_NAME)
        if "is_short" not in _column_names(table):
            ensure_is_short_column(table)
            table = db.open_table(TABLE_NAME)
        if "channel_handle" not in _column_names(table):
            ensure_channel_handle_column(table)
            table = db.open_table(TABLE_NAME)
        table.add(payload)
    if rebuild_indexes:
        rebuild_fts(table)
        ensure_vector_index(table)
    refresh_table()
    return open_table()


def _fts_index_current(table) -> bool:
    rows = table.count_rows()
    try:
        indices = table.list_indices()
    except Exception:
        return False
    for item in indices:
        index_type = str(getattr(item, "index_type", "") or "")
        columns = list(getattr(item, "columns", None) or [])
        if index_type.upper() != "FTS" and "search_text" not in columns and "ocr_text" not in columns:
            continue
        try:
            stats = table.index_stats(item.name)
        except Exception:
            stats = None
        if stats is None:
            continue
        unindexed = int(getattr(stats, "num_unindexed_rows", rows) or 0)
        indexed = int(getattr(stats, "num_indexed_rows", 0) or 0)
        if unindexed == 0 and indexed >= rows:
            return True
    return False


def finalize_writes(*, compact: bool = False) -> dict[str, Any]:
    table = open_table()
    if not _fts_index_current(table):
        rebuild_fts(table)
        table = refresh_table()
    if compact:
        maintain_table(table)
        table = refresh_table()
    index_status = ensure_vector_index(table, allow_inplace=compact)
    scalar_status = ensure_scalar_indexes(open_table())
    refresh_table()
    index_status["scalar_indexes"] = scalar_status
    return index_status


# Scalar indexes that matter at ~2M rows: point lookups (video_id),
# channel pages (channel_id), range filters, and tag membership.
SCALAR_INDEXES = [
    ("video_id", "BTREE"),
    ("channel_id", "BTREE"),
    ("views", "BTREE"),
    ("outlier_score", "BTREE"),
    ("upload_date", "BTREE"),
    ("duration", "BTREE"),
    ("subscriber_count", "BTREE"),
    ("language", "BITMAP"),
    ("is_short", "BITMAP"),
    ("curiosity_types", "LABEL_LIST"),
    ("scroll_stoppers", "LABEL_LIST"),
]


def ensure_scalar_indexes(table=None) -> dict[str, Any]:
    """Create any missing scalar indexes. Never fail a write over these."""
    table = table or open_table()
    names = _column_names(table)
    try:
        indices = list(table.list_indices())
        existing = {str(getattr(item, "name", "") or "") for item in indices}
        existing_columns = {
            column
            for item in indices
            for column in (getattr(item, "columns", None) or [])
        }
    except Exception:
        existing, existing_columns = set(), set()
    created: list[str] = []
    skipped: list[str] = []
    for column, index_type in SCALAR_INDEXES:
        if column not in names or column in existing_columns or f"{column}_idx" in existing:
            skipped.append(column)
            continue
        try:
            try:
                from lancedb.index import BTree, Bitmap, LabelList

                config_cls = {"BTREE": BTree, "BITMAP": Bitmap, "LABEL_LIST": LabelList}[index_type]
                table.create_index(column, config=config_cls(), replace=True)
            except ImportError:
                table.create_scalar_index(column, index_type=index_type)
            created.append(column)
        except Exception:
            skipped.append(column)
    return {"created": created, "skipped": skipped}


def _column_names(table) -> set[str]:
    schema = table.schema
    return {field.name for field in schema}


def schema_ready(table=None) -> bool:
    table = table or open_table()
    return REQUIRED_SEARCH_FIELDS.issubset(_column_names(table))


def ensure_is_short_column(table=None) -> bool:
    """Add a nullable is_short column without rewriting existing rows.

    Search, similar, channel, stats, and health must not call this.
    Returns True when the column was added.
    """
    db = connect()
    table = table or db.open_table(TABLE_NAME)
    if "is_short" in _column_names(table):
        return False
    table.add_columns([pa.field("is_short", pa.bool_())])
    refresh_table()
    return True


def ensure_channel_handle_column(table=None) -> bool:
    """Add a nullable channel_handle column without rewriting existing rows.

    Search, similar, channel, stats, and health must not call this.
    Returns True when the column was added.
    """
    db = connect()
    table = table or db.open_table(TABLE_NAME)
    if "channel_handle" in _column_names(table):
        return False
    table.add_columns([pa.field("channel_handle", pa.string())])
    refresh_table()
    return True


def ensure_search_fields(table=None):
    """Add missing search columns by rewriting the table once.

    This is a write-path helper. Search, similar, stats, and health must not call it.
    """
    db = connect()
    table = table or db.open_table(TABLE_NAME)
    names = _column_names(table)
    if REQUIRED_SEARCH_FIELDS.issubset(names):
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
    refresh_table()
    return open_table()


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


def delete_video_ids(video_ids: list[str] | set[str], *, batch_size: int = 200) -> int:
    """Delete rows by video_id. Returns how many ids were requested for deletion."""
    ids = [video_id for video_id in dict.fromkeys(video_ids) if video_id]
    if not ids:
        return 0
    if not table_exists():
        return 0
    table = open_table()
    for start in range(0, len(ids), batch_size):
        batch = ids[start : start + batch_size]
        quoted = ", ".join("'" + video_id.replace("'", "''") + "'" for video_id in batch)
        table.delete(f"video_id IN ({quoted})")
    refresh_table()
    return len(ids)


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
    item["is_short"] = normalize_is_short(item.get("is_short")) if "is_short" in item else None
    if "channel_handle" in item:
        item["channel_handle"] = normalize_handle(item.get("channel_handle"))
    return item


def _select_columns(table, include_embedding: bool = False, candidate: bool = False) -> list[str]:
    source = CANDIDATE_COLUMNS if candidate else PUBLIC_COLUMNS
    columns = [name for name in source if name in _column_names(table)]
    if include_embedding:
        columns = columns + ["embedding"]
    return columns


def _apply_prefilter(query, filters: dict[str, Any] | None, table=None):
    table = table or open_table()
    clause = filter_clause(filters, columns=_column_names(table))
    if clause:
        return query.where(clause, prefilter=True)
    return query


def fetch_video(video_id: str, include_embedding: bool = False) -> dict[str, Any] | None:
    found = fetch_videos([video_id], include_embedding=include_embedding)
    return found.get(video_id)


def fetch_channel_videos(channel_id: str, limit: int | None = None) -> list[dict[str, Any]]:
    table = open_table()
    columns = _select_columns(table, candidate=True)
    safe_id = channel_id.replace("'", "''")
    rows = (
        table.search()
        .where(f"channel_id = '{safe_id}'", prefilter=True)
        .select(columns)
        .limit(limit or config.CHANNEL_RESULT_LIMIT)
        .to_list()
    )
    return [_normalize_row(row) for row in rows]


def fetch_videos(
    video_ids: list[str],
    include_embedding: bool = False,
) -> dict[str, dict[str, Any]]:
    if not video_ids:
        return {}
    table = open_table()
    columns = _select_columns(table, include_embedding=include_embedding)
    safe_ids = [video_id.replace("'", "''") for video_id in video_ids]
    clause = "video_id IN (" + ", ".join(f"'{video_id}'" for video_id in safe_ids) + ")"
    rows = (
        table.search()
        .where(clause, prefilter=True)
        .select(columns)
        .limit(len(safe_ids))
        .to_list()
    )
    found = {}
    for row in rows:
        item = _normalize_row(row)
        if include_embedding:
            item["embedding"] = row.get("embedding")
        found[item["video_id"]] = item
    return found


def fetch_embeddings(video_ids: list[str]) -> dict[str, Any]:
    """Embeddings only, for image-score fill. Avoids pulling every public
    column (captions, OCR, ...) for hundreds of text-only candidates."""
    if not video_ids:
        return {}
    table = open_table()
    safe_ids = [video_id.replace("'", "''") for video_id in video_ids]
    clause = "video_id IN (" + ", ".join(f"'{video_id}'" for video_id in safe_ids) + ")"
    rows = (
        table.search()
        .where(clause, prefilter=True)
        .select(["video_id", "embedding"])
        .limit(len(safe_ids))
        .to_list()
    )
    return {row["video_id"]: row.get("embedding") for row in rows}


def update_caption(
    video_id: str,
    caption: str,
    labels: list[str],
    curiosity_types: list[str] | None = None,
    scroll_stoppers: list[str] | None = None,
) -> None:
    update_captions(
        [
            {
                "video_id": video_id,
                "caption": caption,
                "labels": labels,
                "curiosity_types": curiosity_types or [],
                "scroll_stoppers": scroll_stoppers or [],
            }
        ]
    )


def ensure_caption_attempts_column(table=None) -> bool:
    db = connect()
    table = table or db.open_table(TABLE_NAME)
    if "caption_attempts" in _column_names(table):
        return False
    table.add_columns([pa.field("caption_attempts", pa.int64())])
    refresh_table()
    return True


def update_captions(updates: list[dict[str, Any]]) -> None:
    if not updates:
        return
    ensure_caption_attempts_column()
    table = open_table()
    stored = fetch_videos([item["video_id"] for item in updates])
    payload = []
    for item in updates:
        video_id = item["video_id"]
        row = dict(stored.get(video_id) or {"video_id": video_id})
        labels = list(item.get("labels") or [])
        curiosity = list(item.get("curiosity_types") or [])
        stoppers = list(item.get("scroll_stoppers") or [])
        row["caption"] = item.get("caption") or ""
        row["labels"] = labels
        payload.append(
            {
                "video_id": video_id,
                "caption": row["caption"],
                "labels": labels,
                "labels_text": labels_to_text(labels),
                "curiosity_types": curiosity,
                "scroll_stoppers": stoppers,
                "search_text": build_search_text(row),
                # Poison-row tracking: count caption-without-tags results.
                "caption_attempts": int(row.get("caption_attempts") or 0)
                + (1 if row["caption"] and not curiosity and not stoppers else 0),
            }
        )
    table.merge_insert("video_id").when_matched_update_all().execute(payload)
    refresh_table()


def update_is_short_flags(flags: dict[str, bool | None]) -> None:
    if not flags:
        return
    table = open_table()
    if "is_short" not in _column_names(table):
        ensure_is_short_column(table)
        table = open_table()
    payload = [{"video_id": video_id, "is_short": normalize_is_short(flag)} for video_id, flag in flags.items()]
    table.merge_insert("video_id").when_matched_update_all().execute(payload)
    refresh_table()


def update_channel_handles(handles: dict[str, str]) -> None:
    """Write @handles onto existing rows. Does not delete rows or rebuild indexes."""
    if not handles:
        return
    table = open_table()
    if "channel_handle" not in _column_names(table):
        ensure_channel_handle_column(table)
        table = open_table()
    payload = []
    for video_id, handle in handles.items():
        normalized = normalize_handle(handle)
        if not video_id or not normalized:
            continue
        payload.append({"video_id": video_id, "channel_handle": normalized})
    if not payload:
        return
    table.merge_insert("video_id").when_matched_update_all().execute(payload)
    refresh_table()


def update_outlier_scores(scores: dict[str, float | None]) -> None:
    if not scores:
        return
    table = open_table()
    payload = [
        {
            "video_id": video_id,
            "outlier_score": None if score is None else float(score),
        }
        for video_id, score in scores.items()
    ]
    table.merge_insert("video_id").when_matched_update_all().execute(payload)
    refresh_table()


def image_score_from_distance(distance: float | None) -> float:
    if distance is None:
        return 0.0
    # LanceDB cosine distance is 1 - cosine similarity.
    return max(-1.0, min(1.0, 1.0 - float(distance)))


def vector_search(
    query_vector: np.ndarray,
    limit: int,
    *,
    exact: bool = False,
    filters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    table = open_table()
    columns = _select_columns(table, candidate=True)
    query = (
        table.search(query_vector.tolist(), vector_column_name="embedding")
        .metric("cosine")
        .select(columns + ["_distance"])
        .limit(limit)
    )
    query = _apply_prefilter(query, filters, table=table)
    # Flat exact scan wins while the index is small; ANN takes over as the
    # table grows toward millions of rows.
    rows = cached_row_count()
    use_exact = exact or (rows is not None and rows <= config.VECTOR_EXACT_MAX_ROWS)
    if use_exact and hasattr(query, "bypass_vector_index"):
        query = query.bypass_vector_index()
    elif not use_exact:
        if hasattr(query, "nprobes"):
            query = query.nprobes(config.VECTOR_NPROBES)
        if hasattr(query, "refine_factor"):
            query = query.refine_factor(config.VECTOR_REFINE_FACTOR)
    rows = query.to_list()
    hits = []
    for row in rows:
        item = _normalize_row(row)
        item["image_score"] = image_score_from_distance(row.get("_distance"))
        hits.append(item)
    return hits


def text_search(
    query: str,
    limit: int,
    filters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """One combined FTS query for the query plus its synonym expansion.

    The previous implementation ran an AND (and often an OR) FTS query per
    synonym variant, each pulling up to `limit` rows from R2. BM25 already
    ranks documents matching more of the expanded terms higher, so a single
    OR query over the expanded terms preserves the intent in one round trip.
    """
    table = open_table()
    columns = _select_columns(table, candidate=True)
    field = "search_text" if "search_text" in _column_names(table) else "ocr_text"
    expanded = expanded_query_string(query).strip() or query.strip()
    hits: list[dict[str, Any]] = []
    try:
        search = table.search(expanded, query_type="fts", fts_columns=field, operator="OR")
        search = _apply_prefilter(search, filters, table=table)
        rows = search.select(columns + ["_score"]).limit(limit).to_list()
    except Exception:
        rows = []
    seen: set[str] = set()
    for row in rows:
        item = _normalize_row(row)
        if item["video_id"] in seen:
            continue
        item["text_score"] = float(row.get("_score") or row.get("score") or 0.0)
        hits.append(item)
        seen.add(item["video_id"])
    if len(hits) < config.LIKE_FALLBACK_MIN_HITS and len(query.strip()) >= 3:
        # Substring scan is a full-table LIKE at scale, so it runs once, for
        # the original query only, and only when FTS found almost nothing.
        for extra in substring_text_search(query, limit, filters=filters):
            if extra["video_id"] not in seen:
                hits.append(extra)
                seen.add(extra["video_id"])
            if len(hits) >= limit:
                break
    return hits[:limit]


def browse_search(
    limit: int,
    filters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Filter-only browse (e.g. ``type:story`` with no free text).

    Uses the scalar-indexed prefilter and returns candidate columns;
    ordering is applied by the caller.
    """
    table = open_table()
    columns = _select_columns(table, candidate=True)
    query = table.search().select(columns).limit(limit)
    query = _apply_prefilter(query, filters, table=table)
    return [_normalize_row(row) for row in query.to_list()]


def substring_text_search(
    query: str,
    limit: int,
    filters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    table = open_table()
    columns = _select_columns(table, candidate=True)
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
    where = " OR ".join(clauses)
    extra = filter_clause(filters, columns=names)
    if extra:
        where = f"({where}) AND ({extra})"
    rows = (
        table.search()
        .where(where, prefilter=True)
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


def _embedding_index_name(table) -> str | None:
    try:
        indices = table.list_indices()
    except Exception:
        return None
    for item in indices:
        columns = list(getattr(item, "columns", None) or [])
        name = getattr(item, "name", None) or ""
        if "embedding" in columns or str(name).startswith("embedding"):
            return str(name)
    return None


def _vector_index_coverage(table) -> dict[str, Any]:
    rows = table.count_rows()
    name = _embedding_index_name(table)
    if not name:
        return {"present": False, "current": False, "rows": rows, "unindexed": rows}
    stats = None
    try:
        stats = table.index_stats(name)
    except Exception:
        stats = None
    indexed = int(getattr(stats, "num_indexed_rows", 0) or 0) if stats is not None else 0
    unindexed = int(getattr(stats, "num_unindexed_rows", rows) or 0) if stats is not None else rows
    current = stats is not None and unindexed == 0 and indexed >= rows
    return {
        "present": True,
        "current": current,
        "rows": rows,
        "indexed": indexed,
        "unindexed": unindexed,
        "name": name,
    }


def ensure_vector_index(table=None, *, allow_inplace: bool = False) -> dict[str, Any]:
    table = table or open_table()
    rows = table.count_rows()
    if rows < config.VECTOR_INDEX_MIN_ROWS:
        return {
            "built": False,
            "skipped": True,
            "rows": rows,
            "threshold": config.VECTOR_INDEX_MIN_ROWS,
            "reason": "table is below the vector-index row threshold",
        }
    coverage = _vector_index_coverage(table)
    if coverage["current"]:
        return {
            "built": False,
            "skipped": True,
            "rows": rows,
            "threshold": config.VECTOR_INDEX_MIN_ROWS,
            "reason": "vector index already covers every row",
            "index_type": "IVF_PQ",
            "metric": "cosine",
        }
    if allow_inplace and coverage["present"] and hasattr(table, "optimize"):
        table.optimize()
        refresh_table()
        table = open_table()
        coverage = _vector_index_coverage(table)
        if coverage["current"]:
            return {
                "built": False,
                "updated": True,
                "skipped": False,
                "rows": rows,
                "threshold": config.VECTOR_INDEX_MIN_ROWS,
                "reason": "updated the existing vector index in place",
                "index_type": "IVF_PQ",
                "metric": "cosine",
            }
    # Scale partitions with table size (~4k rows/partition, capped), and
    # use finer PQ codes once there is enough data to train them. At the
    # planned ~2M rows this is ~488 partitions x 96 sub-vectors.
    num_partitions = max(16, min(1024, rows // 4096))
    num_sub_vectors = 96 if rows >= 100_000 and EMBED_DIM % 96 == 0 else 48
    if EMBED_DIM % num_sub_vectors:
        num_sub_vectors = 32
    try:
        from lancedb.index import IvfPq

        table.create_index(
            "embedding",
            config=IvfPq(
                distance_type="cosine",
                num_partitions=num_partitions,
                num_sub_vectors=num_sub_vectors,
            ),
            replace=True,
        )
    except ImportError:
        table.create_index(
            metric="cosine",
            vector_column_name="embedding",
            index_type="IVF_PQ",
            num_partitions=num_partitions,
            num_sub_vectors=num_sub_vectors,
            replace=True,
        )
    refresh_table()
    return {
        "built": True,
        "skipped": False,
        "rows": rows,
        "threshold": config.VECTOR_INDEX_MIN_ROWS,
        "index_type": "IVF_PQ",
        "metric": "cosine",
    }


def maintain_table(table=None) -> None:
    table = table or open_table()
    retention = timedelta(seconds=max(config.VERSION_RETENTION_SECONDS, config.SEARCH_TTL_SECONDS + 1))
    if hasattr(table, "optimize"):
        table.optimize(cleanup_older_than=retention)
        return
    if hasattr(table, "compact_files"):
        table.compact_files()
    if hasattr(table, "cleanup_old_versions"):
        table.cleanup_old_versions(older_than=retention)


RECALL_TEXT_QUERIES = [
    "black cat",
    "before and after split",
    "shocked face",
    "a pile of money",
    "red arrow pointing at a chart",
]


def _mean(values: list[float]) -> float:
    return float(sum(values) / len(values)) if values else 0.0


def _recall_for_vector(
    vector: np.ndarray,
    k: int,
    *,
    exclude_id: str | None = None,
) -> tuple[float | None, list[float]]:
    fetch = k + (1 if exclude_id else 0)
    exact_hits = vector_search(vector, fetch, exact=True)
    indexed_hits = vector_search(vector, fetch, exact=False)
    if exclude_id:
        exact_hits = [hit for hit in exact_hits if hit["video_id"] != exclude_id][:k]
        indexed_hits = [hit for hit in indexed_hits if hit["video_id"] != exclude_id][:k]
    else:
        exact_hits = exact_hits[:k]
        indexed_hits = indexed_hits[:k]
    exact = [hit["video_id"] for hit in exact_hits]
    indexed = [hit["video_id"] for hit in indexed_hits]
    if not exact:
        return None, []
    recall = len(set(exact) & set(indexed)) / len(exact)
    stored = fetch_videos(exact, include_embedding=True)
    deltas = []
    for hit in exact_hits:
        embedding = (stored.get(hit["video_id"]) or {}).get("embedding")
        old_score = cosine_similarity(vector, embedding)
        deltas.append(abs(old_score - float(hit.get("image_score") or 0.0)))
    return recall, deltas


def recall_at_k(sample_size: int = 20, k: int = 10) -> dict[str, Any]:
    table = open_table()
    rows = table.search().select(["video_id", "embedding"]).limit(table.count_rows()).to_list()
    rng = np.random.default_rng(config.RECALL_SEED)
    if rows:
        chosen = rng.choice(len(rows), size=min(sample_size, len(rows)), replace=False)
        sample_rows = [rows[int(index)] for index in chosen]
    else:
        sample_rows = []

    stored_recalls = []
    score_deltas = []
    for row in sample_rows:
        vector = np.asarray(row["embedding"], dtype=np.float32)
        recall, deltas = _recall_for_vector(vector, k, exclude_id=row["video_id"])
        if recall is None:
            continue
        stored_recalls.append(recall)
        score_deltas.extend(deltas)

    text_recalls = []
    text_status = "skipped"
    text_reason = "SigLIP 2 model was not available"
    try:
        from thumbnail_search.embed import get_embedder

        embedder = get_embedder()
        text_status = "ran"
        text_reason = "embedded fixed text queries with SigLIP 2"
        for query in RECALL_TEXT_QUERIES:
            vector = np.asarray(embedder.embed_query(query), dtype=np.float32)
            recall, deltas = _recall_for_vector(vector, k)
            if recall is None:
                continue
            text_recalls.append(recall)
            score_deltas.extend(deltas)
    except Exception as exc:
        text_status = "skipped"
        text_reason = f"SigLIP 2 model was not available: {exc}"

    indices = []
    try:
        indices = [str(item) for item in table.list_indices()]
    except Exception:
        indices = []
    max_score_delta = max(score_deltas) if score_deltas else 0.0
    return {
        "k": k,
        "seed": config.RECALL_SEED,
        "stored_row_queries": {
            "sample_size": len(stored_recalls),
            "mean_recall": round(_mean(stored_recalls), 4),
            "selection": (
                f"random stored rows with seed {config.RECALL_SEED}; "
                "the query thumbnail itself is excluded from recall"
            ),
        },
        "text_queries": {
            "status": text_status,
            "queries": RECALL_TEXT_QUERIES if text_status == "ran" else [],
            "sample_size": len(text_recalls),
            "mean_recall": round(_mean(text_recalls), 4) if text_recalls else None,
            "selection": text_reason,
        },
        "mean_recall": round(_mean(stored_recalls + text_recalls), 4),
        "max_image_score_delta": round(float(max_score_delta), 6),
        "index_present": bool(indices),
        "indices": indices,
    }


def cached_stats() -> dict[str, Any] | None:
    """Last computed stats, or None. Never scans the table."""
    return dict(_STATS_CACHE) if _STATS_CACHE is not None else None


def stats() -> dict[str, Any]:
    global _STATS_CACHE, _STATS_VERSION
    if not table_exists():
        return {"thumbnails": 0, "channels": 0}
    table = open_table()
    version = int(table.version)
    if _STATS_CACHE is not None and _STATS_VERSION == version:
        return dict(_STATS_CACHE)
    # One scan for every aggregate instead of three full-table scans.
    names = _column_names(table)
    select = [
        name
        for name in ("channel_id", "caption", "curiosity_types", "scroll_stoppers")
        if name in names
    ]
    total = table.count_rows()
    rows = table.search().select(select).limit(total).to_list() if select else []
    payload = {
        "thumbnails": total,
        "channels": len({row.get("channel_id") for row in rows}),
        "captioned": sum(1 for row in rows if row.get("caption")),
        "tagged": sum(
            1 for row in rows if row.get("curiosity_types") or row.get("scroll_stoppers")
        ),
        "table_version": version,
    }
    _STATS_CACHE = payload
    _STATS_VERSION = version
    return dict(payload)
