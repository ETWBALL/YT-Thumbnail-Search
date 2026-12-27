# YT-Thumbnail-Search

Search YouTube thumbnails by what is in the image, including text printed on the thumbnail.

This branch (`ui/search-page`) is the frontend only: search page, results grid, Similar action, infinite scroll, and a small API client. Indexing, embeddings, and ranking live on the backend branch.

## Run locally

To start the API and the search page together, run `bash backend/start.sh`. That one-command start is documented in `backend/README.md`.

No install step. Serve the static files:

```bash
python3 -m http.server 8080
```

Open [http://localhost:8080](http://localhost:8080).

The page always searches the live API. Start the API on port 8000 first, then open [http://localhost:8080](http://localhost:8080). A page served on localhost from a port other than 8000 calls `http://localhost:8000`. When the UI is served by the API, requests stay on the same origin.

Override the API origin with `?api=http://localhost:8000`, or set `localStorage.thumbnailSearch.apiBase`.

If the search API is not running, the page says the search API isn't running.

## Filters

The toolbar Filters control narrows a search by thumbnail type, scroll stoppers, Shorts, outlier score, views, subscriber range, publish date, duration, and language. Tag lists live in `js/tag-config.js`. Filter values are reflected in the page URL so searches can be shared.

Sort options are Best match, Best outliers (relevance blended with outlier performance), and Outlier score only.

Query operators: `"$1M"` exact OCR phrase, `ocr:free`, `title:challenge`, `channel:"Some Channel"`, `caption:split`, `label:money`, `type:story`, `stopper:face`, and `-term` to exclude. An operator-only query such as `type:story stopper:face` browses by filter.

Image and similar-thumbnail search are sorted by strict cosine similarity by default, with a similarity % badge on each result. A Diversify channels toggle restores channel round-robin ordering, a Min similarity slider cuts the tail, and More like this / Less like this buttons refine the query vector toward or away from chosen results. Uploads are normalized before embedding: transparency on white, center-cropped to 16:9 when the aspect is far off, and downscaled to at most 1280px wide.

Clicks, saves, similar, channel, and details actions are logged locally in the browser as a feedback log (Saved view → Export feedback log) for building the relevance golden set. Nothing is sent to the backend.

Upload image, or drop or paste a JPG, PNG, or WebP up to 8 MB, to search by thumbnail.

## API contract

The UI talks to search only through `js/api.js`.

`GET /api/search?q=<query>&limit=36&sort=match|blend|outlier&rerank=true|false&cursor=<opaque>`

`GET /api/similar?video_id=<id>&limit=36&sort=match|blend|outlier&rerank=true|false&cursor=<opaque>`

`GET /api/channel?channel_id=<id>&limit=36&sort=newest|views|outlier&cursor=<opaque>`

`is_short=true|false` can be sent on search, similar, image search, and channel. Leave it out for All.

The first request omits `cursor`. Each later page sends the previous `next_cursor`. If the search expired or the cursor is invalid, the client retries the same GET without `cursor` and with `exclude=<comma-separated video ids>`.

Cursor expiry is `HTTP 410`, or `HTTP 400` with `{ "error": "search_expired" }` or `{ "error": "invalid_cursor" }`.

Both endpoints return:

```json
{
  "search_id": "abc123",
  "next_cursor": "opaque-or-null",
  "results": [
    {
      "video_id": "86hXlxEx6Xw",
      "title": "Video title",
      "channel": "Channel name",
      "channel_id": "UC123",
      "is_short": false,
      "views": 1234567,
      "ocr_text": "BEFORE AFTER",
      "score": 0.91,
      "outlier_score": 3.2,
      "match": "visual",
      "match_reasons": ["image", "ocr"],
      "matched_terms": ["before", "after"],
      "caption": "A split before and after thumbnail.",
      "labels": ["before/after split"],
      "rerank_score": 0.87,
      "rerank_reason": "OCR text and thumbnail cues both support this query."
    }
  ]
}
```

`match` is the legacy field: `"visual"`, `"text"`, or `"both"`. The UI maps those to Image, OCR text, or both when `match_reasons` is missing. `next_cursor: null` means the last page. A response with only `results` still renders as a single page.

Thumbnails load directly from `https://i.ytimg.com/vi/<video_id>/hqdefault.jpg`. Clicking a thumbnail opens a menu with Similar, channel view, and Details. The title still opens `https://www.youtube.com/watch?v=<video_id>` in a new tab.

Recent searches, saved groups, and the technical-details switch are stored in the browser. They are not written to the backend or R2.

## Unfinished on this branch

- The page needs the backend routes above.
