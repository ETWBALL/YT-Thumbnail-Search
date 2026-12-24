# YT-Thumbnail-Search

Search YouTube thumbnails by what is in the image, including text printed on the thumbnail.

This branch (`ui/search-page`) is the frontend only: search page, results grid, Similar action, and a small API client. Indexing, embeddings, and ranking live on the backend branch.

## Run locally

No install step. Serve the static files:

```bash
python3 -m http.server 8080
```

Open [http://localhost:8080](http://localhost:8080).

The page starts in **mock mode** so it can be reviewed without the backend. Example chips run real fixture searches. Type `simulate error` to preview the error state. A nonsense query such as `xyzzy` shows the empty state.

### Switch to the live API

```
http://localhost:8080/?mode=live
http://localhost:8080/?mode=live&api=http://localhost:8000
```

Or set `localStorage.thumbnailSearch.mode = "live"`.

## API contract

The UI talks to search only through `js/api.js`.

`GET /api/search?q=<query>&limit=<n>`

`GET /api/similar?video_id=<id>&limit=<n>`

Both return:

```json
{
  "results": [
    {
      "video_id": "86hXlxEx6Xw",
      "title": "Video title",
      "channel": "Channel name",
      "views": 1234567,
      "ocr_text": "BEFORE AFTER",
      "score": 0.91,
      "outlier_score": 3.2,
      "match": "visual"
    }
  ]
}
```

`match` is `"visual"`, `"text"`, or `"both"`. Optional fields may be omitted; the card hides the corresponding UI.

The client also sends `sort=match|outlier` when a sort is selected. The backend can ignore that until ranking supports it; the UI sorts client-side as well.

Thumbnails load directly from `https://i.ytimg.com/vi/<video_id>/hqdefault.jpg`. Clicking a thumbnail or title opens `https://www.youtube.com/watch?v=<video_id>` in a new tab.

## Unfinished on this branch

- Filters (outlier score, views, subscriber range, publish date, video length, language) are reserved in the toolbar and not wired up.
- Live mode needs the backend routes above.
