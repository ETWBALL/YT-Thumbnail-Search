import json
from pathlib import Path

import numpy as np

from thumbnail_search import config
from thumbnail_search.dataset import filter_english_dataset_videos, sample_whole_channels
from thumbnail_search.language import filter_english_videos
from thumbnail_search.prune import classify_non_english_index, prune_non_english
from thumbnail_search.store import existing_video_ids, reset_connection, write_records


def _embedding(seed: int) -> list[float]:
    rng = np.random.default_rng(seed)
    vector = rng.normal(size=config.EMBED_DIM).astype(np.float32)
    vector /= np.linalg.norm(vector)
    return vector.tolist()


def _record(video_id: str, seed: int, **overrides):
    row = {
        "video_id": video_id,
        "title": f"How to build better thumbnail search systems number {seed}",
        "channel": "English Channel",
        "channel_id": "UCen",
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "views": 100,
        "upload_date": "20240101",
        "duration": 120,
        "language": "en",
        "category": "22",
        "subscriber_count": 1000,
        "ocr_text": "HELLO WORLD TUTORIAL",
        "caption": "",
        "labels": [],
        "curiosity_types": [],
        "scroll_stoppers": [],
        "outlier_score": 1.2,
        "source": "test",
        "is_short": False,
        "embedding": _embedding(seed),
    }
    row.update(overrides)
    return row


def test_classify_preserves_favorites_and_null_english(tmp_path, monkeypatch):
    rows = [
        _record("en1", 1, language=None, title="Building an English search product with embeddings"),
        _record(
            "pl1",
            2,
            channel="MaturaToBzdura",
            channel_id="UCpl",
            language=None,
            title="Jak zdać maturę z matematyki bez stresu i z dobrym wynikiem",
            ocr_text="MATURA PORADNIK",
        ),
        _record(
            "pl2",
            3,
            channel="MaturaToBzdura",
            channel_id="UCpl",
            language="pl",
            title="Egzamin ustny krok po kroku dla uczniów szkoły średniej",
            ocr_text="",
        ),
        _record(
            "fav1",
            4,
            channel="Mark Rober",
            channel_id="UCfav",
            language="es",
            title="Un video en español sobre ciencia divertida para todos",
            ocr_text="CIENCIA",
        ),
        _record(
            "ru1",
            5,
            channel="Russian Tech",
            channel_id="UCru",
            language="ru",
            title="Как настроить сервер правильно и быстро сегодня",
            ocr_text="СЕРВЕР",
        ),
    ]
    plan = classify_non_english_index(
        rows,
        favorite_ids={"UCfav"},
        favorite_names={"mark rober"},
    )
    assert "UCpl" in plan["non_english_channel_ids"]
    assert "UCru" in plan["non_english_channel_ids"]
    assert "UCfav" in plan["favorite_channel_ids"]
    assert "fav1" not in plan["video_ids_to_delete"]
    assert "en1" not in plan["video_ids_to_delete"]
    assert "pl1" in plan["video_ids_to_delete"]
    assert "ru1" in plan["video_ids_to_delete"]
    assert plan["favorite_uploads_preserved"] == 1


def test_prune_dry_run_vs_delete(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", data_dir / "lancedb")
    monkeypatch.setattr(config, "THUMBNAIL_DIR", data_dir / "thumbnails")
    monkeypatch.setattr(config, "CHANNELS_PATH", data_dir / "tracked_channels.json")
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "")
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 100000)
    reset_connection()

    write_records(
        [
            _record("keep-en", 1, language="en"),
            _record(
                "drop-ru",
                2,
                channel="Android Basha",
                channel_id="UCar",
                language=None,
                title="شرح تطبيق اندرويد باشا للمبتدئين بشكل مفصل جدا",
                ocr_text="اندرويد",
            ),
            _record(
                "keep-fav",
                3,
                channel="Favorite Science",
                channel_id="UCfav",
                language="fr",
                title="Une vidéo scientifique amusante pour toute la famille aujourd'hui",
            ),
        ],
        overwrite=True,
    )
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "tracked_channels.json").write_text(
        json.dumps({"channel_ids": ["UCen", "UCar", "UCfav"]})
    )

    dry = prune_non_english(
        dry_run=True,
        favorite_ids={"UCfav"},
        favorite_names={"favorite science"},
        resolve_favorites_network=False,
    )
    assert dry["dry_run"] is True
    assert dry["thumbnails_deleted"] == 0
    assert dry["thumbnails_to_delete"] >= 1
    assert existing_video_ids() == {"keep-en", "drop-ru", "keep-fav"}

    live = prune_non_english(
        dry_run=False,
        favorite_ids={"UCfav"},
        favorite_names={"favorite science"},
        resolve_favorites_network=False,
    )
    assert live["dry_run"] is False
    assert live["thumbnails_deleted"] >= 1
    remaining = existing_video_ids()
    assert "keep-en" in remaining
    assert "keep-fav" in remaining
    assert "drop-ru" not in remaining
    tracked = json.loads((data_dir / "tracked_channels.json").read_text())
    assert "UCar" not in tracked["channel_ids"]
    assert "UCfav" in tracked["channel_ids"]
    reset_connection()


def test_dataset_sampling_skips_non_english_keeps_favorites():
    videos = []
    for i in range(10):
        videos.append(
            {
                "video_id": f"en-{i}",
                "channel_id": "UCen",
                "channel": "English Maker",
                "title": f"How to design better product demos for creators number {i}",
                "language": None,
                "ocr_text": "PRODUCT DEMO",
            }
        )
    for i in range(10):
        videos.append(
            {
                "video_id": f"pl-{i}",
                "channel_id": "UCpl",
                "channel": "MaturaToBzdura",
                "title": f"Jak zdać maturę z matematyki bez stresu część {i} poradnik",
                "language": None,
                "ocr_text": "MATURA",
            }
        )
    for i in range(10):
        videos.append(
            {
                "video_id": f"fav-{i}",
                "channel_id": "UCfav",
                "channel": "Mark Rober",
                "title": f"Un experimento científico divertido número {i} para todos",
                "language": "es",
                "ocr_text": "CIENCIA",
            }
        )

    filtered = filter_english_dataset_videos(
        videos,
        favorite_ids={"UCfav"},
        favorite_names={"mark rober"},
    )
    ids = {video["channel_id"] for video in filtered}
    assert "UCen" in ids
    assert "UCfav" in ids
    assert "UCpl" not in ids

    sampled = sample_whole_channels(
        videos,
        target=15,
        min_videos_per_channel=10,
        seed=1,
        favorite_ids={"UCfav"},
        favorite_names={"mark rober"},
    )
    sampled_channels = {video["channel_id"] for video in sampled}
    assert "UCpl" not in sampled_channels


def test_prune_workflow_is_manual_shares_writer_lock_and_defaults_dry_run():
    text = Path(".github/workflows/thumbnail-search-prune-non-english.yml").read_text()
    assert "workflow_dispatch:" in text
    assert "dry_run" in text
    assert "default: true" in text
    assert "\nschedule:" not in text
    assert "group: thumbnail-r2-index-writer" in text
    assert "cancel-in-progress: false" in text
    assert "python -m thumbnail_search prune-non-english" in text
    assert "GEMINI_API_KEY" not in text


def test_rss_filter_skips_non_english_keeps_favorites():
    french = [
        {
            "video_id": "fr1",
            "channel_id": "UCfr",
            "channel": "Cuisine Facile",
            "title": "Comment préparer une délicieuse tarte aux pommes maison facilement",
            "language": None,
            "ocr_text": "RECETTE",
        }
    ]
    assert (
        filter_english_videos(
            french,
            [],
            favorite_ids=set(),
            favorite_names=set(),
        )
        == []
    )

    favorite = [
        {
            "video_id": "fav1",
            "channel_id": "UCfav",
            "channel": "Mark Rober",
            "title": "Une expérience scientifique amusante pour toute la famille",
            "language": "fr",
            "ocr_text": "",
        }
    ]
    kept = filter_english_videos(
        favorite,
        [],
        favorite_ids={"UCfav"},
        favorite_names={"mark rober"},
    )
    assert len(kept) == 1

    english = [
        {
            "video_id": "en1",
            "channel_id": "UCen",
            "channel": "Dev Channel",
            "title": "How to ship a FastAPI service with background workers safely",
            "language": None,
            "ocr_text": "FASTAPI GUIDE",
        }
    ]
    kept_en = filter_english_videos(
        english,
        [],
        favorite_ids=set(),
        favorite_names=set(),
    )
    assert len(kept_en) == 1
    assert kept_en[0]["language"] == "en"
