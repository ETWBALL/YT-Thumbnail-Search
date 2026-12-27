"""Image similarity: strict ordering, threshold, refinement, upload shaping."""

from __future__ import annotations

import io

import numpy as np
from PIL import Image

from thumbnail_search import search as search_module
from thumbnail_search.search import _rank_image_hits, adjust_query_vector
from thumbnail_search.upload import normalize_upload_image


def _hit(video_id, channel, similarity):
    return {
        "video_id": video_id,
        "channel_id": channel,
        "channel": channel,
        "image_score": similarity,
        "outlier_score": 1.0,
    }


def test_strict_similarity_order_by_default():
    hits = [_hit("a", "chan1", 0.95), _hit("b", "chan1", 0.9), _hit("c", "chan2", 0.8)]
    ranked = _rank_image_hits(
        [dict(h) for h in hits], sort="match", filters=None, diversify=False, min_similarity=None
    )
    assert [row["video_id"] for row in ranked] == ["a", "b", "c"]
    assert ranked[0]["similarity"] == 0.95


def test_diversify_round_robins_channels():
    hits = [_hit("a", "chan1", 0.95), _hit("b", "chan1", 0.9), _hit("c", "chan2", 0.8)]
    ranked = _rank_image_hits(
        [dict(h) for h in hits], sort="match", filters=None, diversify=True, min_similarity=None
    )
    assert [row["video_id"] for row in ranked] == ["a", "c", "b"]


def test_min_similarity_threshold():
    hits = [_hit("a", "chan1", 0.95), _hit("b", "chan2", 0.4)]
    ranked = _rank_image_hits(
        [dict(h) for h in hits], sort="match", filters=None, diversify=False, min_similarity=0.8
    )
    assert [row["video_id"] for row in ranked] == ["a"]


def test_adjust_query_vector_more_and_less(monkeypatch):
    embeddings = {
        "pos": [0.0, 1.0],
        "neg": [1.0, 0.0],
    }
    monkeypatch.setattr(
        search_module, "fetch_embeddings", lambda ids: {i: embeddings[i] for i in ids if i in embeddings}
    )
    base = np.asarray([1.0, 0.0], dtype=np.float32)
    moved = adjust_query_vector(base, more_like=["pos"], less_like=["neg"])
    assert moved[1] > 0.5
    assert abs(float(np.linalg.norm(moved)) - 1.0) < 1e-5


def test_normalize_upload_white_background_and_16_9(tmp_path):
    image = Image.new("RGBA", (400, 400), (255, 0, 0, 0))  # fully transparent
    path = tmp_path / "upload.png"
    image.save(path)
    normalized = normalize_upload_image(path)
    with Image.open(normalized) as result:
        assert result.mode == "RGB"
        assert result.width / result.height == 16 / 9 or abs(result.width / result.height - 16 / 9) < 0.01
        # Transparent red on white, not black.
        assert result.getpixel((0, 0))[0] > 240


def test_normalize_upload_downscales(tmp_path):
    image = Image.new("RGB", (2560, 1440), (10, 20, 30))
    path = tmp_path / "big.jpg"
    image.save(path)
    normalized = normalize_upload_image(path)
    with Image.open(normalized) as result:
        assert result.width == 1280
        assert result.height == 720
