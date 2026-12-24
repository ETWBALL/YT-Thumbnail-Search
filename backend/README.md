# Thumbnail search backend

This directory documents the backend on `software-engineer/thumbnail-search-backend`. The search page lives on a separate branch.

A query such as `black cat` or `before and after split` is embedded with SigLIP 2, matched against stored thumbnail embeddings, and merged with text from OCR, captions, labels, and titles. Exact printed-text matches are boosted.

## What it stores

Each indexed thumbnail keeps:

- video id, title, channel, channel id
- thumbnail URL (`https://i.ytimg.com/vi/<video id>/hqdefault.jpg`)
- SigLIP 2 embedding
- OCR text printed on the thumbnail
- caption and labels from Gemma 4 26B A4B (`gemma-4-26b-a4b-it`) through the Gemini API, when `GEMINI_API_KEY` is available
- `curiosity_types` and `scroll_stoppers`, stored as slug arrays
- views, upload date, duration, language, category, subscriber count
- outlier score when the channel has enough videos

The outlier score is `views / median(views of about 10 recent uploads from the same channel)`.

SigLIP 2 stays the image-to-search matcher. Gemma is used only to write a short caption and pick labels from a fixed list: before/after split, arrow, shocked face, money, chart, text overlay, comparison, close-up face, animal, product shot.

If `GEMINI_API_KEY` is missing, the caption/label/tag step still runs and leaves those fields empty. It does not invent captions or tags.

Curiosity types and scroll stoppers are defined in `thumbnail_search/tag_config.py`. Stored and returned values are slugs:

- curiosity types: `moment`, `story`, `result`, `transformation`, `novelty`
- scroll stoppers: `face`, `large_face`, `recognizable_face`, `familiar_interface`, `big_round_number`, `money`, `danger_or_movement`, `strong_emotion`, `bright_colors`, `visually_pleasing`

Changing that config file only requires re-running tagging on thumbnails already indexed. Embeddings and OCR do not need to be rebuilt.

## Setup

Python 3.11+ is required. CPU is enough for a few thousand thumbnails.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
```

On a CUDA machine, install the matching GPU wheels for `torch` and `torchvision` instead of the CPU index.

Captioning reads the Gemini key only from the server-side environment variable `GEMINI_API_KEY`. A gitignored local `.env` file is loaded if present:

```bash
# .env  — do not commit this file
GEMINI_API_KEY=your-key-here
```

Optional AI rerank can use `THUMBNAIL_RERANK_API_KEY`.

Do not commit LanceDB files, downloaded thumbnails, model weights, search-session caches, caption caches, or secrets. Those paths are gitignored under `data/` and `.env`.

## Index a small set

The indexer downloads `ScriptSmith/sponsorblock-youtube-metadata-2024` (`video_metadata`), samples **whole channels** that have at least 10 videos, downloads each thumbnail once, embeds it with SigLIP 2, runs OCR, captions it with Gemma when a key is present, and writes LanceDB.

```bash
python -m thumbnail_search index --target 3000
```

Useful flags:

- `--target 3000` — stop after adding whole channels until at least this many videos are selected
- `--min-videos 10` — skip channels with fewer uploads in the dataset
- `--overwrite` — rebuild the table from scratch

## Captioning

To caption thumbnails that are already indexed:

```bash
python -m thumbnail_search caption
python -m thumbnail_search tag
python -m thumbnail_search tag --force
```

`caption` and `tag` both fill captions, labels, `curiosity_types`, and `scroll_stoppers`. They do not rebuild embeddings or OCR. Results are cached by video id so a thumbnail is not captioned twice. Use `--force` after changing `tag_config.py`. Gemma requests can take about 9 to 35 seconds. HTTP 503 and other transient errors are retried with backoff.

If a stored caption is model reasoning text, such as one starting with `The user wants`, redo those rows and their cache entries without rebuilding embeddings or OCR:

```bash
python -m thumbnail_search redo-captions
```

A response with no valid caption JSON is not stored and is not cached as a success, so it can be retried.

The first run downloads SigLIP 2 weights and RapidOCR models.

## Run the API

```bash
python -m thumbnail_search serve --host 0.0.0.0 --port 8000
```

### Search page contract

First page:

```http
GET /api/search?q=<query>&limit=36&sort=&rerank=
```

Later pages use the same endpoint with `cursor=`:

```http
GET /api/search?cursor=<search_id>:<offset>&limit=36
```

If a saved search has expired, the API returns **HTTP 410**. Retry as a fresh search and pass the already shown video IDs:

```http
GET /api/search?q=<query>&limit=36&exclude=<id1>,<id2>,<id3>
```

`exclude` is a comma-separated list of video IDs to leave out.

Response:

```json
{
  "search_id": "8f3c...",
  "next_cursor": "8f3c...:36",
  "results": [
    {
      "video_id": "dQw4w9WgXcQ",
      "title": "Video title",
      "channel": "Channel name",
      "views": 1234567,
      "ocr_text": "BEFORE AFTER",
      "score": 0.12,
      "outlier_score": 3.2,
      "match": "both",
      "match_reasons": ["image", "ocr"],
      "matched_terms": ["BEFORE", "AFTER"],
      "caption": "",
      "labels": [],
      "curiosity_types": [],
      "scroll_stoppers": [],
      "rerank_score": null
    }
  ]
}
```

`next_cursor` is `null` when there is no next page. `match` is `"visual" | "text" | "both"`. `match_reasons` can include `image`, `ocr`, `caption`, `label`, and `title`. `matched_terms` are the OCR words the UI can highlight. `rerank_score` is `null` when rerank was not used.

`sort` is applied before the first page is saved. Use `match` (default) or `outlier`.

`rerank` is optional. When it is off or absent, the API uses the fast combined search. When it is on (`1`, `true`, `yes`, or `on`), the optional AI rerank scores the top candidates and keeps the strong matches before the first page is saved. Scores are cached. If no rerank model or key is available, the API keeps the fast ranking, leaves `rerank_score` null, and reports that it could not call a model.

Optional filters, applied before the first page is saved:

- `min_outlier`, `max_outlier`
- `min_views`, `max_views`
- `min_subscribers`, `max_subscribers`
- `published_after`, `published_before` (`YYYYMMDD` or `YYYY-MM-DD`)
- `min_duration`, `max_duration` (seconds)
- `language`
- `curiosity_type` — comma-separated curiosity type slugs. A thumbnail matches if it has any of the requested slugs.
- `scroll_stopper` — comma-separated scroll stopper slugs. A thumbnail matches if it has any of the requested slugs.

When both `curiosity_type` and `scroll_stopper` are set, both groups must match. These filters are applied before the first page is saved.

Similar thumbnails use the same result shape and cursor pagination:

```http
GET /api/similar?video_id=<id>&limit=36
GET /api/similar?cursor=<search_id>:<offset>&limit=36
```

The UI can lazy-load thumbnail images from YouTube and request the next page before the user reaches the bottom. The backend returns a stable ordered page and the next cursor. Score ties break by video ID, and duplicate videos are removed.

CLI checks:

```bash
python -m thumbnail_search search "black cat" --limit 8
python -m thumbnail_search similar VIDEO_ID --limit 8
python -m thumbnail_search stats
```

## New uploads

Tracked channel ids are saved after indexing. Favorite channels are listed in `favorites.txt`, one channel name, handle, or link per line. Comments start with `#`. The daily update resolves each line to a channel ID and caches the resolution in `data/favorites_cache.json`. Adding a line is enough; no code change is required.

```bash
python -m thumbnail_search resolve-favorites
python -m thumbnail_search update-rss
```

Favorite channels keep every new upload. Other tracked channels are queued until views settle, then kept only if the outlier score is above the cutoff.

Defaults, both overridable:

- `THUMBNAIL_VIEW_SETTLE_DAYS=3` — wait this many days after upload before judging a non-favorite video
- `THUMBNAIL_OUTLIER_CUTOFF=1.5` — keep a settled non-favorite video only if views / channel median is above this value

The update output reports favorite resolution, queued videos, kept outliers, and curiosity-type balance. If one curiosity type is missing from the newly kept non-favorite thumbnails, that type is listed as thin. If `GEMINI_API_KEY` is missing, the output says the type balance could not be checked.

When `GEMINI_API_KEY` is available, the update also fills captions and tags for newly indexed thumbnails.

Feeds are read from `https://www.youtube.com/feeds/videos.xml?channel_id=<channel id>`. Search results load thumbnail images from YouTube.

### Daily launchd job on macOS

The backend is meant to run on a MacBook. A launchd job is included but not installed automatically.

```bash
bash backend/launchd/install.sh
bash backend/launchd/uninstall.sh
```

The job runs `python -m thumbnail_search update-rss` every day at 09:00. If the Mac is asleep at that time, launchd runs the missed calendar job after the Mac wakes. Logs go to `data/update-rss.log`.

## Dataset attribution

Starting metadata comes from [ScriptSmith/sponsorblock-youtube-metadata-2024](https://huggingface.co/datasets/ScriptSmith/sponsorblock-youtube-metadata-2024), config `video_metadata`. The dataset is licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Credit: Adam Smith, SponsorBlock YouTube Metadata Dataset (2025). The underlying videos and thumbnails belong to their creators.

```bibtex
@dataset{sponsorblock_youtube_metadata_2024,
  title={SponsorBlock YouTube Metadata Dataset},
  author={Smith, Adam},
  year={2025},
  url={https://huggingface.co/datasets/ScriptSmith/sponsorblock-youtube-metadata-2024}
}
```
