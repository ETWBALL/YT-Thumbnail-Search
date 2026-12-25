from thumbnail_search.rerank import rerank_results, rerank_status


def test_rerank_without_model_does_not_invent_scores(monkeypatch):
    monkeypatch.setattr("thumbnail_search.rerank.RERANK_API_KEY", None)
    rows = [{"video_id": "a", "score": 0.4, "title": "one"}]
    ranked, status = rerank_results("black cat", rows)
    assert status["available"] is False
    assert status["ran"] is False
    assert ranked[0]["rerank_score"] is None
    assert "reason" in rerank_status()
