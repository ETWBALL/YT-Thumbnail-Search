from thumbnail_search.filters import apply_filters, apply_sort
from thumbnail_search.sessions import decode_cursor, encode_cursor


def test_cursor_round_trip():
    cursor = encode_cursor("abc123", 36)
    assert decode_cursor(cursor) == ("abc123", 36)


def test_filters_and_outlier_sort():
    rows = [
        {"video_id": "b", "views": 10, "outlier_score": 1.2, "score": 0.9, "language": "en", "upload_date": "20240102", "duration": 100, "subscriber_count": 50},
        {"video_id": "a", "views": 1000, "outlier_score": 4.5, "score": 0.2, "language": "en", "upload_date": "20240601", "duration": 400, "subscriber_count": 5000},
        {"video_id": "c", "views": 800, "outlier_score": 2.0, "score": 0.5, "language": "ru", "upload_date": "20240301", "duration": 200, "subscriber_count": 800},
    ]
    filtered = apply_filters(rows, {"min_views": 100, "language": "en"})
    assert [row["video_id"] for row in filtered] == ["a"]
    ordered = apply_sort(rows, "outlier")
    assert [row["video_id"] for row in ordered] == ["a", "c", "b"]
