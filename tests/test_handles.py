"""Channel @handle storage and resolution.

These tests never call YouTube or R2. Lookups are injected.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from thumbnail_search import config
from thumbnail_search.channels import empty_registry
from thumbnail_search.favorites import parse_favorites, resolve_entry, resolve_favorites
from thumbnail_search.handles import (
    CHANNEL_ID_RE,
    backfill_channel_handles,
    lookup_handle_by_channel_id,
    normalize_handle,
    parse_channel_page,
)
from thumbnail_search.language import filter_english_videos, is_favorite_channel
from thumbnail_search.rss import fetch_channel_feed, update_from_rss
from thumbnail_search.store import (
    SCHEMA,
    fetch_video,
    open_table,
    reset_connection,
    write_records,
)

ROOT = Path(__file__).resolve().parents[1]
DEVANNA_ID = "UC" + "d" * 22
OTHER_ID = "UC" + "e" * 22
TUAN_ID = "UC" + "t" * 22


def _embedding(seed: int) -> list[float]:
    rng = np.random.default_rng(seed)
    vector = rng.normal(size=config.EMBED_DIM).astype(np.float32)
    vector /= np.linalg.norm(vector)
    return vector.tolist()


def _record(video_id: str, seed: int, **overrides):
    row = {
        "video_id": video_id,
        "title": f"title {video_id}",
        "channel": "Channel",
        "channel_id": DEVANNA_ID,
        "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "views": 10,
        "upload_date": "20240101",
        "duration": 30,
        "language": "en",
        "category": "22",
        "subscriber_count": 10,
        "ocr_text": "HELLO",
        "caption": "keep",
        "labels": [],
        "curiosity_types": ["moment"],
        "scroll_stoppers": ["face"],
        "outlier_score": 1.0,
        "source": "test",
        "is_short": False,
        "embedding": _embedding(seed),
    }
    row.update(overrides)
    return row


@pytest.fixture
def local_store(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "LANCEDB_DIR", data_dir / "lancedb")
    monkeypatch.setattr(config, "THUMBNAIL_DIR", data_dir / "thumbnails")
    monkeypatch.setattr(config, "THUMBNAIL_LANCEDB_URI", "")
    monkeypatch.setattr(config, "VECTOR_INDEX_MIN_ROWS", 100000)
    reset_connection()
    yield data_dir
    reset_connection()


def test_parse_channel_page_uses_vanity_handle_not_other_channels():
    html = """
    <a href="https://www.youtube.com/channel/UCeeeeeeeeeeeeeeeeeeeeee">other</a>
    <link rel="canonical" href="https://www.youtube.com/channel/UCdddddddddddddddddddddd">
    <title>DevAnna - YouTube</title>
    <script>
    "canonicalBaseUrl":"/@WrongChannel"
    "canonicalBaseUrl":"/@WrongChannel"
    "vanityChannelUrl":"http://www.youtube.com/@itsdevanna"
    "ownerUrls":["http://www.youtube.com/@itsdevanna"]
    </script>
    """
    parsed = parse_channel_page(html, final_url="https://www.youtube.com/channel/UCdddddddddddddddddddddd")
    assert parsed["channel_id"] == "UC" + "d" * 22
    assert parsed["title"] == "DevAnna"
    assert parsed["handle"] == "@itsdevanna"


def test_display_name_is_not_a_handle():
    assert normalize_handle("DevAnna") is None
    assert normalize_handle("Tuan Le") is None
    assert normalize_handle("GEN") is None
    assert normalize_handle("@itsdevanna") == "@itsdevanna"
    assert normalize_handle("https://www.youtube.com/@tuann_lee/videos") == "@tuann_lee"
    assert normalize_handle("@UC" + "a" * 22) is None


def test_handle_resolves_without_name_search():
    def search(query):
        raise AssertionError(query)

    result = resolve_entry(
        "@itsdevanna",
        fetch_url=lambda url: {
            "channel_id": DEVANNA_ID,
            "title": "DevAnna",
            "handle": "@itsdevanna",
            "reason": None,
        },
        search=search,
    )
    assert result["status"] == "resolved"
    assert result["channel_id"] == DEVANNA_ID
    assert result["handle"] == "@itsdevanna"
    assert result["reason"] == "exact handle"


def test_missing_handle_does_not_fall_back_to_name_search():
    def search(query):
        raise AssertionError(query)

    result = resolve_entry(
        "@missinghandle",
        fetch_url=lambda url: {
            "channel_id": None,
            "title": None,
            "handle": None,
            "reason": "HTTP 404",
        },
        search=search,
    )
    assert result["status"] == "unresolved"
    assert result["channel_id"] is None


def test_channel_id_resolves_without_name_search():
    seen = []

    def fetch_url(url):
        seen.append(url)
        return {
            "channel_id": DEVANNA_ID,
            "title": "DevAnna",
            "handle": "@itsdevanna",
            "reason": None,
        }

    def search(query):
        raise AssertionError(query)

    result = resolve_entry(DEVANNA_ID, fetch_url=fetch_url, search=search)
    assert result["status"] == "resolved"
    assert result["handle"] == "@itsdevanna"
    assert result["reason"] == "exact channel id"
    assert seen == [f"https://www.youtube.com/channel/{DEVANNA_ID}"]


def test_channel_id_stays_resolved_when_handle_page_fails():
    def search(query):
        raise AssertionError(query)

    result = resolve_entry(
        DEVANNA_ID,
        fetch_url=lambda url: {"channel_id": None, "title": None, "handle": None, "reason": "HTTP 500"},
        search=search,
    )
    assert result["status"] == "resolved"
    assert result["channel_id"] == DEVANNA_ID
    assert result["handle"] is None


def test_unique_name_fetches_the_channel_id_url():
    seen = []

    def fetch_url(url):
        seen.append(url)
        return {
            "channel_id": TUAN_ID,
            "title": "Tuan Le",
            "handle": "@tuann_lee",
            "reason": None,
        }

    result = resolve_entry(
        "Tuan Le",
        fetch_url=fetch_url,
        search=lambda query: [{"channel_id": TUAN_ID, "title": "Tuan Le"}],
    )
    assert seen == [f"https://www.youtube.com/channel/{TUAN_ID}"]
    assert result["status"] == "resolved"
    assert result["handle"] == "@tuann_lee"
    assert result["reason"] == "exact channel title match"


def test_resolve_favorites_skips_ambiguous_names(tmp_path):
    path = tmp_path / "favorites.txt"
    path.write_text("@itsdevanna\nDevAnna\n" + TUAN_ID + "\n")
    cache = tmp_path / "favorites_cache.json"

    def fetch_url(url):
        if url.endswith("@itsdevanna"):
            return {
                "channel_id": DEVANNA_ID,
                "title": "DevAnna",
                "handle": "@itsdevanna",
                "reason": None,
            }
        if url.endswith(TUAN_ID):
            return {
                "channel_id": TUAN_ID,
                "title": "Tuan Le",
                "handle": "@tuann_lee",
                "reason": None,
            }
        raise AssertionError(url)

    def search(query):
        assert query == "DevAnna"
        return [
            {"channel_id": DEVANNA_ID, "title": "DevAnna"},
            {"channel_id": OTHER_ID, "title": "DevAnna"},
        ]

    result = resolve_favorites(path, cache, fetch_url=fetch_url, search=search)
    assert result["channel_ids"] == [DEVANNA_ID, TUAN_ID]
    assert [item["entry"] for item in result["unresolved"]] == ["DevAnna"]
    assert "ambiguous" in result["unresolved"][0]["reason"]
    by_entry = {item["entry"]: item for item in result["resolved"]}
    assert by_entry["@itsdevanna"]["handle"] == "@itsdevanna"
    assert by_entry[TUAN_ID]["handle"] == "@tuann_lee"

    def fetch_url_again(url):
        raise AssertionError(f"resolved favorite should stay cached: {url}")

    def search_again(query):
        assert query == "DevAnna"
        return [
            {"channel_id": DEVANNA_ID, "title": "DevAnna"},
            {"channel_id": OTHER_ID, "title": "DevAnna"},
        ]

    again = resolve_favorites(path, cache, fetch_url=fetch_url_again, search=search_again)
    assert again["channel_ids"] == [DEVANNA_ID, TUAN_ID]
    assert [item["entry"] for item in again["unresolved"]] == ["DevAnna"]


def test_new_thumbnails_store_handle_and_feed_uses_channel_id(monkeypatch):
    indexed = {}

    def fake_index(videos, overwrite=False, deadline=None, caption=True):
        indexed["videos"] = videos
        return {"indexed_now": len(videos)}

    def fake_feed(channel_id):
        assert channel_id == DEVANNA_ID
        return [
            {
                "video_id": "freshvid1",
                "title": "New upload",
                "channel": "DevAnna",
                "channel_id": channel_id,
                "views": 5,
                "upload_date": "20240102",
                "thumbnail_url": "https://i.ytimg.com/vi/freshvid1/hqdefault.jpg",
                "source": "rss",
            }
        ]

    monkeypatch.setattr(
        "thumbnail_search.rss.resolve_favorites",
        lambda: {
            "channel_ids": [DEVANNA_ID],
            "resolved": [
                {
                    "entry": "@itsdevanna",
                    "channel_id": DEVANNA_ID,
                    "title": "DevAnna",
                    "handle": "@itsdevanna",
                    "status": "resolved",
                }
            ],
            "unresolved": [
                {
                    "entry": "GEN",
                    "reason": "ambiguous: multiple channels share this exact name",
                    "status": "unresolved",
                }
            ],
        },
    )
    monkeypatch.setattr("thumbnail_search.rss.parse_favorites", lambda: ["@itsdevanna", "GEN"])
    monkeypatch.setattr("thumbnail_search.rss.resolve_channels", empty_registry)
    monkeypatch.setattr("thumbnail_search.rss.existing_video_ids", lambda: set())
    monkeypatch.setattr("thumbnail_search.rss.load_pending", lambda: [])
    monkeypatch.setattr("thumbnail_search.rss.save_pending", lambda pending: None)
    monkeypatch.setattr("thumbnail_search.rss.fetch_channel_feed", fake_feed)
    monkeypatch.setattr("thumbnail_search.rss.fetch_channel_videos", lambda channel_id: [])
    monkeypatch.setattr("thumbnail_search.rss.index_videos", fake_index)
    monkeypatch.setattr("thumbnail_search.rss.vision_available", lambda: False)
    monkeypatch.setattr("thumbnail_search.rss.thin_curiosity_report", lambda *args, **kwargs: {})
    monkeypatch.setattr("thumbnail_search.rss.table_exists", lambda: False)
    monkeypatch.setattr("thumbnail_search.rss.stats", lambda: {"videos": 1})
    monkeypatch.setattr("thumbnail_search.rss.count_unfinished_captions", lambda video_ids=None: 0)

    summary = update_from_rss(channel_ids=[DEVANNA_ID], limit=5, caption_new_only=True)
    assert indexed["videos"][0]["channel_id"] == DEVANNA_ID
    assert indexed["videos"][0]["channel"] == "DevAnna"
    assert indexed["videos"][0]["channel_handle"] == "@itsdevanna"
    assert summary["skipped_favorites"][0]["entry"] == "GEN"
    assert "skipped favorites: GEN" in summary["result_summary"]


def test_fetch_channel_feed_looks_up_handle_by_channel_id(monkeypatch):
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/">
      <title>DevAnna</title>
      <entry>
        <yt:videoId>abcdefghijk</yt:videoId>
        <title>Hello</title>
        <published>2024-01-02T00:00:00+00:00</published>
        <media:group>
          <media:community><media:statistics views="12"/></media:community>
        </media:group>
      </entry>
    </feed>
    """
    seen = {}

    class Response:
        content = xml.encode()

        def raise_for_status(self):
            return None

    def fake_get(url, timeout=20.0, follow_redirects=True):
        seen["url"] = url
        return Response()

    def fake_lookup(channel_id):
        seen["lookup"] = channel_id
        assert CHANNEL_ID_RE.fullmatch(channel_id)
        assert " " not in channel_id
        return "@itsdevanna"

    monkeypatch.setattr("thumbnail_search.rss.httpx.get", fake_get)
    monkeypatch.setattr("thumbnail_search.rss.lookup_handle_by_channel_id", fake_lookup)
    videos = fetch_channel_feed(DEVANNA_ID)
    assert seen["url"] == f"https://www.youtube.com/feeds/videos.xml?channel_id={DEVANNA_ID}"
    assert seen["lookup"] == DEVANNA_ID
    assert videos[0]["channel"] == "DevAnna"
    assert videos[0]["channel_id"] == DEVANNA_ID
    assert videos[0]["channel_handle"] == "@itsdevanna"
    assert videos[0]["video_id"] == "abcdefghijk"


def test_shared_display_name_does_not_keep_the_wrong_channel():
    wrong = [
        {
            "video_id": "other1",
            "channel_id": OTHER_ID,
            "channel": "DevAnna",
            "channel_handle": "@someoneelse",
            "title": "Comment préparer une délicieuse tarte aux pommes maison facilement",
            "language": "fr",
            "ocr_text": "RECETTE",
        }
    ]
    assert (
        filter_english_videos(
            wrong,
            [],
            favorite_ids={DEVANNA_ID},
            favorite_handles={"itsdevanna"},
            favorite_names={"DevAnna", "devanna"},
        )
        == []
    )
    right = [
        {
            "video_id": "right1",
            "channel_id": DEVANNA_ID,
            "channel": "DevAnna",
            "channel_handle": "@itsdevanna",
            "title": "Une vidéo scientifique amusante pour toute la famille",
            "language": "fr",
            "ocr_text": "",
        }
    ]
    kept = filter_english_videos(right, [], favorite_handles={"itsdevanna"})
    assert [video["video_id"] for video in kept] == ["right1"]
    assert is_favorite_channel(channel_id=OTHER_ID, channel_name="DevAnna", favorite_names={"DevAnna"}) is False


def test_lookup_ignores_names_and_invalid_ids(monkeypatch):
    def explode(*_args, **_kwargs):
        raise AssertionError("invalid ids must not be fetched")

    monkeypatch.setattr("thumbnail_search.handles.httpx.get", explode)
    assert lookup_handle_by_channel_id("DevAnna") is None
    assert lookup_handle_by_channel_id("fav") is None
    assert lookup_handle_by_channel_id("") is None


def test_store_round_trip_keeps_handle(local_store):
    write_records([_record("vid1", 1, channel="DevAnna", channel_handle="@itsdevanna")], overwrite=True)
    stored = fetch_video("vid1")
    assert stored["channel"] == "DevAnna"
    assert stored["channel_id"] == DEVANNA_ID
    assert stored["channel_handle"] == "@itsdevanna"
    assert stored["caption"] == "keep"


def test_write_adds_handle_column_without_dropping_rows(local_store):
    import lancedb

    old_schema = pa.schema([field for field in SCHEMA if field.name != "channel_handle"])
    legacy = _record("legacy", 1, caption="keep me")
    legacy.pop("channel_handle", None)
    arrays = [pa.array([legacy.get(field.name)], type=field.type) for field in old_schema]
    db = lancedb.connect(str(local_store / "lancedb"))
    db.create_table("thumbnails", data=pa.Table.from_arrays(arrays, schema=old_schema))
    reset_connection()

    write_records([_record("fresh", 2, channel_handle="@itsdevanna")])
    assert open_table().count_rows() == 2
    assert fetch_video("legacy")["caption"] == "keep me"
    assert fetch_video("legacy")["channel_handle"] is None
    assert fetch_video("fresh")["channel_handle"] == "@itsdevanna"


def test_read_does_not_add_handle_column(local_store):
    import lancedb

    old_schema = pa.schema([field for field in SCHEMA if field.name != "channel_handle"])
    legacy = _record("legacy", 1)
    arrays = [pa.array([legacy.get(field.name)], type=field.type) for field in old_schema]
    db = lancedb.connect(str(local_store / "lancedb"))
    db.create_table("thumbnails", data=pa.Table.from_arrays(arrays, schema=old_schema))
    reset_connection()
    before = open_table().version
    stored = fetch_video("legacy")
    assert stored["caption"] == "keep"
    assert "channel_handle" not in {field.name for field in open_table().schema}
    assert open_table().version == before


def test_backfill_writes_handles_by_channel_id_and_skips_unknown(local_store):
    write_records(
        [
            _record("a", 1, channel="DevAnna", channel_id=DEVANNA_ID, channel_handle=None),
            _record("b", 2, channel="DevAnna", channel_id=DEVANNA_ID, channel_handle=None),
            _record("c", 3, channel="Tuan Le", channel_id=TUAN_ID, channel_handle=None),
        ],
        overwrite=True,
    )
    seen = []

    def lookup(channel_id):
        seen.append(channel_id)
        assert CHANNEL_ID_RE.fullmatch(channel_id)
        assert channel_id not in {"DevAnna", "Tuan Le"}
        if channel_id == DEVANNA_ID:
            return "@itsdevanna"
        return None

    summary = backfill_channel_handles(lookup=lookup)
    assert summary["deleted"] == 0
    assert summary["updated_channels"] == 1
    assert summary["updated_videos"] == 2
    assert summary["unresolved"] == [
        {"channel_id": TUAN_ID, "reason": "no handle found for this channel id"}
    ]
    assert seen == [DEVANNA_ID, TUAN_ID]
    assert open_table().count_rows() == 3
    assert fetch_video("a")["channel_handle"] == "@itsdevanna"
    assert fetch_video("b")["channel_handle"] == "@itsdevanna"
    assert fetch_video("b")["caption"] == "keep"
    assert fetch_video("c")["channel_handle"] is None
    assert fetch_video("c")["channel"] == "Tuan Le"

    seen.clear()
    again = backfill_channel_handles(lookup=lookup)
    assert again["already_had_handle"] == 2
    assert again["updated_videos"] == 0
    assert seen == [TUAN_ID]


def test_favorites_file_uses_required_handles():
    entries = parse_favorites(ROOT / "favorites.txt")
    handles = {
        "@BrycentOffScript",
        "@FieldNotesByBrycent",
        "@ermExplains",
        "@itsdevanna",
        "@ColinandSamir",
        "@MarkRober",
        "@JetBrainsAcademy",
        "@AprilynneAlter",
        "@dreadjordan",
        "@askvinh",
        "@heyclicky",
        "@DavidPerellChannel",
        "@tuann_lee",
    }
    ambiguous_names = {
        "GEN",
        "How Money Works",
        "IShowSpeed",
        "Rob Walling",
        "viyaura",
        "Johnny Harris",
        "Davie Fogarty",
    }
    assert set(entries) == handles | ambiguous_names
    assert "DevAnna" not in entries
    assert "Tuan Le" not in entries
    assert "Vinh Giang" not in entries
    assert all(entry.strip() for entry in entries)
    text = (ROOT / "favorites.txt").read_text()
    assert text.startswith("#")
    payload = json.dumps(entries)
    assert "DevAnna" not in payload
    assert "Tuan Le" not in payload
