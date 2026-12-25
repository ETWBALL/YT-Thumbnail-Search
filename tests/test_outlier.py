from thumbnail_search.outlier import compute_outlier_scores


def test_outlier_score_uses_recent_channel_median():
    videos = []
    for index, views in enumerate([100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 400]):
        videos.append(
            {
                "video_id": f"v{index}",
                "channel_id": "chan",
                "views": views,
                "upload_date": f"202401{index+1:02d}",
            }
        )
    scores = compute_outlier_scores(videos, window=10, min_others=5)
    assert scores["v10"] == 4.0
    assert scores["v0"] == 1.0


def test_outlier_score_missing_when_channel_is_small():
    videos = [
        {"video_id": "a", "channel_id": "chan", "views": 10, "upload_date": "20240101"},
        {"video_id": "b", "channel_id": "chan", "views": 20, "upload_date": "20240102"},
    ]
    scores = compute_outlier_scores(videos, window=10, min_others=5)
    assert scores["a"] is None
    assert scores["b"] is None
