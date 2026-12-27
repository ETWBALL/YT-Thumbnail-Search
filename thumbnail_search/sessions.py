from __future__ import annotations

import json
import sqlite3
import time
import uuid
from typing import Any

from thumbnail_search.config import SEARCH_TTL_SECONDS, SESSION_DB_PATH, ensure_data_dirs


class SearchExpired(Exception):
    """Raised when a saved search ID is missing or past its expiry."""


def _connect() -> sqlite3.Connection:
    ensure_data_dirs()
    conn = sqlite3.connect(SESSION_DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS searches (
            search_id TEXT PRIMARY KEY,
            payload TEXT NOT NULL,
            expires_at REAL NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def save_search(payload: dict[str, Any], ttl_seconds: int = SEARCH_TTL_SECONDS) -> str:
    search_id = uuid.uuid4().hex
    payload = dict(payload)
    payload["search_id"] = search_id
    expires_at = time.time() + ttl_seconds
    with _connect() as conn:
        conn.execute(
            "INSERT INTO searches (search_id, payload, expires_at) VALUES (?, ?, ?)",
            (search_id, json.dumps(payload), expires_at),
        )
        conn.execute("DELETE FROM searches WHERE expires_at < ?", (time.time(),))
        conn.commit()
    return search_id


def load_search(search_id: str) -> dict[str, Any]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT payload, expires_at FROM searches WHERE search_id = ?",
            (search_id,),
        ).fetchone()
    if row is None:
        raise SearchExpired(search_id)
    payload, expires_at = row
    if float(expires_at) < time.time():
        with _connect() as conn:
            conn.execute("DELETE FROM searches WHERE search_id = ?", (search_id,))
            conn.commit()
        raise SearchExpired(search_id)
    return json.loads(payload)


def encode_cursor(search_id: str, offset: int) -> str:
    return f"{search_id}:{offset}"


def decode_cursor(cursor: str) -> tuple[str, int]:
    try:
        search_id, offset_text = cursor.split(":", 1)
        offset = int(offset_text)
    except ValueError as exc:
        raise ValueError("Cursor must look like <search_id>:<offset>") from exc
    if not search_id or offset < 0:
        raise ValueError("Cursor must look like <search_id>:<offset>")
    return search_id, offset
