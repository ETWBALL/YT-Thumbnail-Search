from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from thumbnail_search import config
from thumbnail_search.store import open_table, reset_connection, write_records
from thumbnail_search.upload import UploadError, detect_image_format, validate_image_bytes


def _embedding(seed: int) -> list[float]:
    rng = np.random.default_rng(seed)
    vector = rng.normal(size=config.EMBED_DIM).astype(np.float32)
    vector /= np.linalg.norm(vector)
    return vector.tolist()


def _record(video_id: str, seed: int, **overrides):
    row = {
        "video_id": video_id,
        "title": f"title {video_id}",
        "channel": "channel",
        "channel_id": "UC123",
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "views": 100,
        "upload_date": "20240101",
        "duration": 120,
        "language": "en",
        "category": "22",
        "subscriber_count": 1000,
        "ocr_text": "",
        "caption": "",
        "labels": [],
        "curiosity_types": ["moment"],
        "scroll_stoppers": ["face"],
        "outlier_score": 1.2,
        "source": "test",
        "embedding": _embedding(seed),
    }
    row.update(overrides)
    return row


def _image_bytes(fmt: str = "JPEG", size=(320, 180), color=(20, 80, 160)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format=fmt)
    return buffer.getvalue()


@pytest.fixture
def upload_client(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", data_dir / "lancedb")
    monkeypatch.setattr(config, "THUMBNAIL_DIR", data_dir / "thumbnails")
    monkeypatch.setattr(config, "SESSION_DB_PATH", data_dir / "search_sessions.sqlite")
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "")
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 100000)
    monkeypatch.setattr(config, "UPLOAD_MAX_BYTES", 8 * 1024 * 1024)
    monkeypatch.setattr("thumbnail_search.sessions.SESSION_DB_PATH", data_dir / "search_sessions.sqlite")
    reset_connection()
    write_records(
        [
            _record("vid1", 1, curiosity_types=["moment"], scroll_stoppers=["face"]),
            _record("vid2", 2, curiosity_types=["story"], scroll_stoppers=["money"]),
            _record("vid3", 3, curiosity_types=["novelty"], scroll_stoppers=["face"]),
        ],
        overwrite=True,
    )

    class FakeEmbedder:
        def embed_images(self, paths):
            return np.asarray([_embedding(1)], dtype=np.float32)

    monkeypatch.setattr("thumbnail_search.embed.get_embedder", lambda: FakeEmbedder())
    from thumbnail_search.api import app

    with TestClient(app) as client:
        yield client, data_dir
    reset_connection()


def test_detects_allowed_types_by_content():
    assert detect_image_format(_image_bytes("JPEG")) == "JPEG"
    assert detect_image_format(_image_bytes("PNG")) == "PNG"
    assert detect_image_format(_image_bytes("WEBP")) == "WEBP"
    assert detect_image_format(b"not-an-image") is None


def test_rejects_non_image_and_oversized_bytes():
    with pytest.raises(UploadError) as unsupported:
        validate_image_bytes(b"GIF89a-not-allowed")
    assert unsupported.value.status_code == 415
    assert unsupported.value.error == "unsupported_image_type"

    with pytest.raises(UploadError) as too_large:
        validate_image_bytes(_image_bytes(), max_bytes=10)
    assert too_large.value.status_code == 413
    assert too_large.value.error == "image_too_large"


def test_upload_search_returns_search_shape_and_does_not_change_table(upload_client):
    client, data_dir = upload_client
    table = open_table()
    before_rows = table.count_rows()
    before_version = table.version
    response = client.post(
        "/api/search-image",
        files={"image": ("thumb.jpg", _image_bytes("JPEG"), "image/jpeg")},
        data={"limit": "2", "curiosity_type": "moment,novelty", "scroll_stopper": "face"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) >= {"search_id", "next_cursor", "results"}
    assert payload["results"]
    assert all(row["match"] == "visual" for row in payload["results"])
    assert {row["video_id"] for row in payload["results"]} <= {"vid1", "vid3"}
    after = open_table()
    assert after.count_rows() == before_rows
    assert after.version == before_version
    upload_dir = data_dir / "uploads"
    leftovers = list(upload_dir.glob("*")) if upload_dir.exists() else []
    assert leftovers == []


def test_upload_search_accepts_query_fields_and_exclude(upload_client):
    client, _data_dir = upload_client
    first = client.post(
        "/api/search-image?limit=2&exclude=vid1",
        files={"image": ("shot.png", _image_bytes("PNG"), "image/png")},
    )
    assert first.status_code == 200
    ids = [row["video_id"] for row in first.json()["results"]]
    assert "vid1" not in ids
    cursor = first.json()["next_cursor"]
    if cursor:
        later = client.get(f"/api/search?cursor={cursor}&limit=2")
        assert later.status_code == 200
        assert later.json()["search_id"] == first.json()["search_id"]


def test_upload_endpoint_rejects_bad_files(upload_client):
    client, data_dir = upload_client
    bad = client.post(
        "/api/search-image",
        files={"image": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad.status_code == 415
    assert bad.json()["error"] == "unsupported_image_type"

    gif = BytesIO()
    Image.new("RGB", (32, 32), (1, 2, 3)).save(gif, format="GIF")
    wrong = client.post(
        "/api/search-image",
        files={"image": ("anim.gif", gif.getvalue(), "image/gif")},
    )
    assert wrong.status_code == 415
    assert wrong.json()["error"] == "unsupported_image_type"

    huge = client.post(
        "/api/search-image",
        files={"image": ("big.jpg", b"\xff\xd8\xff" + b"0" * (8 * 1024 * 1024), "image/jpeg")},
    )
    assert huge.status_code == 413
    assert huge.json()["error"] == "image_too_large"

    upload_dir = data_dir / "uploads"
    leftovers = list(upload_dir.glob("*")) if upload_dir.exists() else []
    assert leftovers == []


def test_upload_file_deleted_when_embedding_fails(upload_client, monkeypatch):
    client, data_dir = upload_client

    class Boom:
        def embed_images(self, paths):
            raise RuntimeError("embed failed")

    monkeypatch.setattr("thumbnail_search.embed.get_embedder", lambda: Boom())
    with pytest.raises(RuntimeError, match="embed failed"):
        client.post(
            "/api/search-image",
            files={"image": ("thumb.webp", _image_bytes("WEBP"), "image/webp")},
        )
    upload_dir = data_dir / "uploads"
    leftovers = list(upload_dir.glob("*")) if upload_dir.exists() else []
    assert leftovers == []
