import os
import uuid

import numpy as np
import pytest

from thumbnail_search import config
from thumbnail_search.store import fetch_videos, finalize_writes, reset_connection, vector_search, write_records

ENDPOINT = os.environ.get("THUMBNAIL_S3_TEST_ENDPOINT", "http://127.0.0.1:9000").rstrip("/")
ACCESS_KEY = os.environ.get("THUMBNAIL_S3_TEST_ACCESS_KEY", "minioadmin")
SECRET_KEY = os.environ.get("THUMBNAIL_S3_TEST_SECRET_KEY", "minioadmin")
BUCKET = os.environ.get("THUMBNAIL_S3_TEST_BUCKET", "thumbnail-test")


def _minio_available() -> str | None:
    try:
        import httpx

        response = httpx.get(f"{ENDPOINT}/minio/health/live", timeout=1.0)
        if response.status_code >= 500:
            return f"S3-compatible server at {ENDPOINT} returned HTTP {response.status_code}"
    except Exception as exc:
        return f"S3-compatible server is not available at {ENDPOINT}: {exc}"
    try:
        import boto3  # noqa: F401
    except Exception:
        return "boto3 is required to prepare the S3 integration-test bucket"
    return None


SKIP_REASON = _minio_available()


def _embedding(seed: int) -> list[float]:
    rng = np.random.default_rng(seed)
    vector = rng.normal(size=config.EMBED_DIM).astype(np.float32)
    vector /= np.linalg.norm(vector)
    return vector.tolist()


def _record(video_id: str, seed: int) -> dict:
    return {
        "video_id": video_id,
        "title": video_id,
        "channel": "channel",
        "channel_id": "UC123",
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "views": 10,
        "upload_date": "20240101",
        "duration": 10,
        "language": "en",
        "category": "1",
        "subscriber_count": 10,
        "ocr_text": "CAT",
        "caption": "",
        "labels": [],
        "curiosity_types": ["moment"],
        "scroll_stoppers": ["face"],
        "outlier_score": 1.0,
        "source": "test",
        "embedding": _embedding(seed),
    }


@pytest.mark.skipif(SKIP_REASON is not None, reason=SKIP_REASON or "")
def test_s3_write_and_search(tmp_path, monkeypatch):
    import boto3
    from botocore.client import Config

    client = boto3.client(
        "s3",
        endpoint_url=ENDPOINT,
        aws_access_key_id=ACCESS_KEY,
        aws_secret_access_key=SECRET_KEY,
        region_name="us-east-1",
        config=Config(s3={"addressing_style": "path"}),
    )
    existing = [bucket["Name"] for bucket in client.list_buckets().get("Buckets", [])]
    if BUCKET not in existing:
        client.create_bucket(Bucket=BUCKET)

    prefix = f"lancedb-{uuid.uuid4().hex}"
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "THUMBNAIL_DIR", tmp_path / "data" / "thumbnails")
    monkeypatch.setattr(config, "LANCEDB_DIR", tmp_path / "data" / "lancedb")
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", f"s3://{BUCKET}/{prefix}")
    monkeypatch.setattr(config, "R2_ACCOUNT_ID", "")
    monkeypatch.setattr(config, "R2_ACCESS_KEY_ID", ACCESS_KEY)
    monkeypatch.setattr(config, "R2_SECRET_ACCESS_KEY", SECRET_KEY)
    monkeypatch.setattr(config, "R2_REGION", "us-east-1")
    monkeypatch.setattr(config, "THUMBNAIL_S3_ENDPOINT", ENDPOINT)
    monkeypatch.setattr(config, "THUMBNAIL_S3_ALLOW_HTTP", True)
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 100000)
    reset_connection()
    try:
        write_records([_record("a", 1), _record("b", 2)], overwrite=True)
        finalize_writes(compact=False)
        found = fetch_videos(["a", "b"])
        hits = vector_search(np.asarray(_embedding(1), dtype=np.float32), 2, exact=True)
        assert set(found) == {"a", "b"}
        assert hits[0]["video_id"] == "a"
        assert not (tmp_path / "data" / "lancedb").exists()
    finally:
        reset_connection()
