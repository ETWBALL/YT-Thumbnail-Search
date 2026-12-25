from thumbnail_search.dataset import sample_whole_channels


def test_sampling_keeps_whole_channels():
    videos = []
    for channel in range(6):
        for item in range(10):
            videos.append({"video_id": f"{channel}-{item}", "channel_id": f"c{channel}"})
    sampled = sample_whole_channels(videos, target=25, min_videos_per_channel=10, seed=1)
    counts = {}
    for video in sampled:
        counts[video["channel_id"]] = counts.get(video["channel_id"], 0) + 1
    assert sampled
    assert all(count == 10 for count in counts.values())
    assert len(sampled) >= 25
