# Thumbnail search backend

This directory documents the backend on `software-engineer/thumbnail-search-backend`. The search page lives on a separate branch.

A query such as `black cat` or `before and after split` is embedded with SigLIP 2, matched against stored thumbnail embeddings, and merged with text from OCR, captions, labels, and titles. Exact printed-text matches are boosted.

## What it stores

Each indexed thumbnail keeps:

- video id, title, channel, channel handle (`@name`), channel id
- thumbnail URL (`https://i.ytimg.com/vi/<video id>/hqdefault.jpg`)
- SigLIP 2 embedding
- OCR text printed on the thumbnail
- caption and labels from a vision-model fallback chain, starting with Gemini `gemini-helium`, when `GEMINI_API_KEY` or a fallback key is available
- `curiosity_types` and `scroll_stoppers`, stored as slug arrays
- views, upload date, duration, language, category, subscriber count
- outlier score when the channel has enough videos
- `is_short`, a Shorts flag that is `true`, `false`, or empty when the flag is still unknown

The outlier score is `views / median(views of about 10 recent uploads from the same channel)`.

SigLIP 2 stays the image-to-search matcher. A vision model writes a detailed caption and picks labels from a fixed list: before/after split, arrow, shocked face, money, chart, text overlay, comparison, close-up face, animal, product shot.

If no caption provider key is available, the caption/label/tag step still runs and leaves those fields empty. It does not invent captions or tags.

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

Captioning reads provider keys from the server-side environment: `GEMINI_API_KEY`, and optional fallbacks `GROQ_API_KEY`, `NVIDIA_API_KEY`, and `OPENROUTER_API_KEY`. A missing fallback key skips that provider. A gitignored local `.env` file is loaded if present. Copy `.env.example` and fill in values locally. Do not commit `.env`.

Optional AI rerank can use `THUMBNAIL_RERANK_API_KEY`.

### LanceDB storage

When `THUMBNAIL_LANCEDB_URI` is empty, the index stays in the local folder `data/lancedb`.

When `THUMBNAIL_LANCEDB_URI` is set, searches and writes use that URI directly. The intended value is `s3://<bucket>/lancedb` on Cloudflare R2. The Mac keeps no copy and no disk cache of the LanceDB files. These settings are read from the environment or the gitignored `.env` only:

- `THUMBNAIL_LANCEDB_URI` — `s3://<bucket>/lancedb`
- `R2_ACCOUNT_ID` — used to build `https://<R2_ACCOUNT_ID>.r2.cloudflarestorage.com`
- `R2_ACCESS_KEY_ID`
- `R2_SECRET_ACCESS_KEY`
- `R2_REGION` — `auto`
- `THUMBNAIL_S3_ENDPOINT` — optional override for an S3-compatible server such as MinIO. Leave empty for Cloudflare R2.
- `THUMBNAIL_S3_ALLOW_HTTP` — set to `1` only when the optional S3 endpoint uses HTTP.

If `THUMBNAIL_LANCEDB_URI` is set and a key is missing, or R2 cannot be reached, the process fails with a clear error. It does not open the local folder as a fallback. The local folder is used only when `THUMBNAIL_LANCEDB_URI` is absent. In R2 mode the process does not create `data/lancedb`.

The connection and table are opened once and reused. `THUMBNAIL_READ_CONSISTENCY_SECONDS` (default 5) lets later searches see rows added by the daily update. Writes also reopen the table.

Small local files stay on the Mac: search sessions, caption cache, rerank cache, pending uploads, tracked channels, index manifest, and favorites cache.

Do not commit LanceDB files, downloaded thumbnails, model weights, search-session caches, caption caches, or secrets. Those paths are gitignored under `data/` and `.env`. The launchd plist does not contain R2 keys; the daily job reads them from the environment or `.env`.

## Index a small set

The indexer downloads `ScriptSmith/sponsorblock-youtube-metadata-2024` (`video_metadata`), samples **whole channels** that have at least 10 videos, downloads each thumbnail once, embeds it with SigLIP 2, runs OCR, captions it with the vision fallback chain when a provider key is present, and writes LanceDB. After a thumbnail is embedded, OCRed, and indexed, the downloaded JPEG is deleted. Set `THUMBNAIL_KEEP_THUMBNAILS=1` to keep the files.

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

`caption` and `tag` both fill captions, labels, `curiosity_types`, and `scroll_stoppers`. They do not rebuild embeddings or OCR. A tqdm progress bar shows thumbnails done, remaining, and speed. Skipped and failed thumbnails count as done. A finished caption (caption plus at least one curiosity type or scroll stopper) is cached by video id and is not captioned again. Rows that already have captions and tags are skipped, so a stopped run can resume. A caption with no tags stays unfinished. `--limit 500` captions at most 500 unfinished thumbnails, then stops. Captions and tags are written to the index in batches of `THUMBNAIL_CAPTION_BATCH_SIZE` (default 64). If the run is interrupted with Ctrl+C, the finished captions still waiting in the current batch are written before the process exits. Use `--force` after changing `tag_config.py`. Each model gets two attempts for a timeout, a transport error, or HTTP 408, 429, 500, 502, 503, or 504, then the next model is tried. Any other failure moves on after one attempt. The per-attempt timeout is 30 seconds (`THUMBNAIL_CAPTION_TIMEOUT_SECONDS`). A model that returns 429 or fails three times is skipped for the rest of the run (circuit breaker) instead of being retried for every thumbnail. The chain starts at `gemini-helium` and switches provider before trying the next Google model.

If a stored caption is model reasoning text, such as one starting with `The user wants`, redo those rows and their cache entries without rebuilding embeddings or OCR:

```bash
python -m thumbnail_search redo-captions
```

A response with no valid caption JSON is not stored and is not cached as a success, so it can be retried.

The first run downloads SigLIP 2 weights and RapidOCR models.

## Run everything with one command

The backend checkout is the repo root. The search page lives on `ui/search-page` in a separate worktree.

From the backend repo root:

```bash
git worktree add ../YT-Thumbnail-Search-ui ui/search-page
bash backend/start.sh
```

`backend/start.sh` starts the API with `.venv/bin/python -m thumbnail_search serve --port 8000` and serves the UI folder with `python3 -m http.server 8080`. The default UI folder is `../YT-Thumbnail-Search-ui` relative to the repo root. Set `THUMBNAIL_UI_DIR` to use a different folder.

When `/health` responds, the script opens `http://localhost:8080/?api=http://localhost:8000`. The search page always calls the live API.

Stop both servers with Ctrl+C.

The script exits with a clear message if `.venv/bin/python` is missing, the UI folder is missing, or port 8000 or 8080 is already in use.

## Run the API

```bash
.venv/bin/python -m thumbnail_search serve --host 0.0.0.0 --port 8000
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
      "channel_handle": "@channel",
      "channel_id": "UC123",
      "is_short": null,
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

Optional filters, applied as a LanceDB prefilter before the candidate limit and before the first page is saved:

- `min_outlier`, `max_outlier`
- `min_views`, `max_views`
- `min_subscribers`, `max_subscribers`
- `published_after`, `published_before` (`YYYYMMDD` or `YYYY-MM-DD`)
- `min_duration`, `max_duration` (seconds)
- `language`
- `curiosity_type` — comma-separated curiosity type slugs. A thumbnail matches if it has any of the requested slugs.
- `scroll_stopper` — comma-separated scroll stopper slugs. A thumbnail matches if it has any of the requested slugs.
- `is_short` — `true` or `false`. Leave it out to include every video. Unknown flags match neither `true` nor `false`.

When both `curiosity_type` and `scroll_stopper` are set, both groups must match. These filters are applied before the first page is saved.

`POST /api/search` and `POST /api/similar` accept the same filters as the GET endpoints, including `is_short`.

Similar thumbnails use the same result shape and cursor pagination:

```http
GET /api/similar?video_id=<id>&limit=36
GET /api/similar?cursor=<search_id>:<offset>&limit=36
```

Upload a thumbnail or screenshot to find visually similar indexed thumbnails:

```http
POST /api/search-image
Content-Type: multipart/form-data
```

Send the file in the form field `image`. These fields can be sent as form fields or query parameters:

- `limit`
- `sort` — `match` or `outlier`
- `rerank`
- `curiosity_type`
- `scroll_stopper`
- `exclude` — comma-separated video IDs, used when the UI re-sends the image after an expired cursor
- `is_short` — `true` or `false`. Leave it out to include every video.

The first response uses the same shape as search: `{ "search_id", "next_cursor", "results" }`. Later pages are fetched with `GET /api/search?cursor=<search_id>:<offset>&limit=36`. An expired cursor returns HTTP 410.

Only JPG, PNG, and WebP are accepted. The type is checked from the file content, not the filename. The size cap is 8 MB. An unsupported or non-image file returns HTTP 415 with `"error": "unsupported_image_type"`. A file over the cap returns HTTP 413 with `"error": "image_too_large"`. The uploaded file is deleted right after embedding, including on errors, and it is never added to the index. Upload search only reads the index.

Every search, similar, image-search, and channel result includes `channel_id`, `channel_handle`, and `is_short`. `channel_handle` is the YouTube `@tag`, or `null` when that row has not been filled yet. `is_short` is `true`, `false`, or `null` when the flag is unknown. If the index does not have an `is_short` or `channel_handle` column yet, reads treat the missing value as unknown and do not rewrite the table.

### Channel view

List the indexed thumbnails for one channel:

```http
GET /api/channel?channel_id=<channel id>&limit=36&sort=newest|views|outlier
GET /api/channel?cursor=<search_id>:<offset>&limit=36
```

The response uses the same paging as search: `{ "search_id", "next_cursor", "results" }`, plus `"channel"` with the channel name and `"channel_handle"` with the `@tag` when a row has one. The default sort is newest first. `views` sorts by views, and `outlier` sorts by `outlier_score`. Only that channel's indexed thumbnails are returned. An expired cursor returns HTTP 410. `is_short=true|false` can narrow the list.

The UI can lazy-load thumbnail images from YouTube and request the next page before the user reaches the bottom. The backend returns a stable ordered page and the next cursor. Score ties break by video ID, and duplicate videos are removed.

CLI checks:

```bash
python -m thumbnail_search search "black cat" --limit 8
python -m thumbnail_search similar VIDEO_ID --limit 8
python -m thumbnail_search stats
python -m thumbnail_search recall-index
```

A vector index on `embedding` uses cosine distance and IVF_PQ when the installed LanceDB supports it. It is built only when the table has at least `THUMBNAIL_VECTOR_INDEX_MIN_ROWS` rows (default 1000). Indexed search uses `THUMBNAIL_VECTOR_NPROBES` (default 32) and `THUMBNAIL_VECTOR_REFINE_FACTOR` (default 3). While the table is at or below `THUMBNAIL_VECTOR_EXACT_MAX_ROWS` (default 20000) search bypasses the ANN index and uses an exact flat scan, which is faster and higher-recall at that size; above it the IVF_PQ index takes over, with partitions scaled at roughly one per 4096 rows (capped at 1024) so the same code path serves the current few thousand rows and the planned ~2M. Write finalization also creates scalar indexes (BTREE on `video_id`/`channel_id`/numeric filter columns, BITMAP on `language`/`is_short`, LABEL_LIST on the tag columns) so point lookups, channel pages, and prefilters stay indexed at scale. The daily update updates that index in place when LanceDB can add the new rows, rebuilds it only when rows were added or the index is stale, and skips the rebuild when nothing changed. `recall-index` compares indexed search with exact search. Stored-row queries are chosen at random with `THUMBNAIL_RECALL_SEED` (default 10), and the query thumbnail itself is excluded. If SigLIP 2 is available, the command also embeds a fixed set of text queries.

`image_score` is `1 - _distance` from LanceDB cosine search.

Text search uses the full-text index first. The LIKE substring fallback runs only when that index found fewer than `THUMBNAIL_LIKE_FALLBACK_MIN_HITS` matches (default 3), because a LIKE scan can read every row in R2.

Search, similar, stats, and health requests do not rewrite the table. Schema rewrites stay on write commands. Compaction and old-version cleanup run only from the daily update. `THUMBNAIL_VERSION_RETENTION_SECONDS` keeps old versions longer than a saved search can still be reading them; the default is twice `THUMBNAIL_SEARCH_TTL_SECONDS`, and at least 3600 seconds.

Sorts: `match` (relevance), `blend` (0.7 normalized relevance + 0.3 log-scaled outlier performance, returned as `blended_score`), and `outlier` (performance only). Query operators (`"$1M"` exact OCR, `ocr:`, `title:`, `channel:`, `caption:`, `label:`, `type:`, `stopper:`, `-term`) are parsed generally for any topic; operator-only queries browse by filter.

Image/similar search: strict similarity ordering by default (`diversify=true` for channel round-robin), `min_similarity` threshold, `more_like`/`less_like` video ID lists for Rocchio-style query refinement, and `similarity` on each result. The metadata reranker is ignored for image search because it cannot judge visual similarity. Uploads are normalized (white background, 16:9 center crop when aspect is far off, max 1280px wide) before embedding.

Relevance measurement: `python -m thumbnail_search eval-relevance` scores judged queries in `evals/relevance.json` (precision/recall/nDCG/MRR at k). Add judged video IDs from the UI feedback-log export as the golden set grows; unjudged queries are skipped.

Search responses include `query_ms` and per-stage `timings_ms` (embed, vector search, parallel text-search wall time, image-score fill, rerank, cache hits). LanceDB does not expose an R2 request count, so `storage_requests` is `null`.

Search-path tuning, all overridable by environment: `THUMBNAIL_VECTOR_CANDIDATES` / `THUMBNAIL_TEXT_CANDIDATES` (default 192 each), `THUMBNAIL_SAVED_RESULT_LIMIT` (default 384), `THUMBNAIL_SEARCH_CACHE_TTL_SECONDS` (default 60, repeat searches are served from an in-memory cache keyed by table version), `THUMBNAIL_INDEX_READY_TTL_SECONDS` (default 60, index readiness is not re-checked against R2 on every request), and `THUMBNAIL_PREWARM` (default on; loads the SigLIP model and opens the index in a background thread at startup so the first search does not pay cold start). `/health` only reads cached readiness/stats and never scans the table.

## New uploads

Tracked channel ids are saved after indexing. Favorite channels are listed in `favorites.txt`, one YouTube handle (`@name`), channel ID, or channel link per line. Comments start with `#`. A display name is resolved only when exactly one channel has that exact title. If several channels share the name, the line is skipped and reported, and it is not used to pick a channel. A handle or channel ID is never looked up by display name. The resolved row stores the channel ID and the `@handle`. The daily update caches that resolution in `data/favorites_cache.json`. Adding a line is enough; no code change is required.

New thumbnails are read from `https://www.youtube.com/feeds/videos.xml?channel_id=<channel id>` after the handle or link has been turned into a channel ID. The channel ID stays the feed key because it is already unique. Each newly indexed row stores the display name, the channel ID, and `channel_handle`.

```bash
python -m thumbnail_search resolve-favorites
python -m thumbnail_search update-rss
```

`resolve-favorites` prints the resolved channel IDs and handles, and lists any favorite line it skipped.

Favorite channels keep every new upload. Other tracked channels are queued until views settle, then kept only if the outlier score is above the cutoff.

Defaults, both overridable:

- `THUMBNAIL_VIEW_SETTLE_DAYS=3` — wait this many days after upload before judging a non-favorite video
- `THUMBNAIL_OUTLIER_CUTOFF=1.5` — keep a settled non-favorite video only if views / channel median is above this value

The update output reports favorite resolution, queued videos, kept outliers, and curiosity-type balance. If one curiosity type is missing from the newly kept non-favorite thumbnails, that type is listed as thin. If `GEMINI_API_KEY` is missing, the output says the type balance could not be checked.

When a caption provider key is available, `update-rss` also fills captions and tags for newly indexed thumbnails, then captions anything still missing. `--limit 500` indexes at most 500 new thumbnails and uses any leftover budget to caption missing rows. Overflow videos stay in the pending queue. Rows that already have captions are skipped, so a stopped run can resume.

The cloud jobs split that work. `python -m thumbnail_search caption-previous --limit 2000` scans every indexed thumbnail and captions up to 2,000 that still need a caption or tags. A row with a caption but neither curiosity tags nor scroll-stopper tags is included. It does not add new thumbnails. `python -m thumbnail_search caption-uncaptioned --limit 2000` captions up to 2,000 indexed thumbnails that are not fully captioned, and it does not scan rows that already have a caption and tags. A thumbnail is not fully captioned when its caption is empty, or when it has a caption but neither curiosity tags nor scroll-stopper tags. `python -m thumbnail_search add-thumbnails --limit 5000` finds and indexes up to 5,000 new uploads and leaves them uncaptioned. It does not write captions or tags, and it does not caption the older uncaptioned backlog. Captioning is left to the caption jobs. The add command prints `added` and `remaining`. The caption commands print `added`, `captioned`, and `remaining`. If more remain than the cap, the run stops at the cap and reports how many are left. On GitHub Actions, these jobs also stop starting new work 20 minutes before the 6-hour timeout, flush any finished captions that are still waiting in the current batch, and print that summary. The strict uncaptioned job counts remaining rows with the same not-fully-captioned rule.

The daily update fills `is_short` for new uploads. A video is a Short only when `https://www.youtube.com/shorts/<video id>` resolves as a Short. Duration is not used, because Shorts can be up to 3 minutes and RSS rows store duration as empty.

Feeds are read from `https://www.youtube.com/feeds/videos.xml?channel_id=<channel id>`. Search results load thumbnail images from YouTube.

### Channel handle backfill

Existing rows can be filled later with:

```bash
python -m thumbnail_search backfill-handles
```

The command adds a nullable `channel_handle` column when it is missing, without rewriting embeddings, OCR, or captions. It then looks up each channel at `https://www.youtube.com/channel/<channel id>` and writes the `@handle`. It does not search by display name. Rows that already have a handle are skipped unless `--force` is passed. A channel ID with no handle on the page is reported and left empty. The command does not delete rows and it does not rebuild the vector index. It is not part of Add new thumbnails or the cloud workflows. Do not run it while another job is writing the index.

### Shorts backfill

Existing rows can be filled later with:

```bash
python -m thumbnail_search backfill-shorts
```

Run this only after captioning finishes. It adds the `is_short` column if it is missing, without rewriting existing rows, then checks each video's YouTube Shorts URL. Rows that already have `true` or `false` are skipped unless `--force` is passed. Checks run several at a time, and each finished batch is written before the next batch starts, so an interrupted run keeps the labels already saved. It only writes the flag. It does not rebuild embeddings, OCR, captions, or the vector index. Do not run it while captioning is writing to the index.

At the end it prints how many videos were checked, how many were labeled Shorts, how many were labeled long-form, how many were already labeled, and how many are still unknown.

### Daily launchd job on macOS

The backend is meant to run on a MacBook. A launchd job is included but not installed automatically.

```bash
bash backend/launchd/install.sh
bash backend/launchd/uninstall.sh
```

The job runs `python -m thumbnail_search update-rss` every day at 09:00. If the Mac is asleep at that time, launchd runs the missed calendar job after the Mac wakes. Logs go to `data/update-rss.log`.

### Cloud jobs on GitHub Actions

Four cloud jobs write the same R2 index. Each can be started manually with **Run workflow** (`workflow_dispatch`). None of these jobs has a schedule. They share the concurrency group `thumbnail-r2-index-writer` with `cancel-in-progress: false`, so a second run waits until the first finishes.

- **Caption previous thumbnails** (`.github/workflows/thumbnail-search-caption-previous.yml`) runs `python -m thumbnail_search caption-previous --limit 2000`. It scans every indexed thumbnail and captions rows that still need a caption or tags, including a caption that is missing both curiosity tags and scroll-stopper tags. It does not add new thumbnails, and it does not rewrite a row that already has a caption and tags.
- **Caption uncaptioned thumbnails** (`.github/workflows/thumbnail-search-caption-uncaptioned.yml`) runs `python -m thumbnail_search caption-uncaptioned --limit 2000`. It captions only indexed thumbnails that are not fully captioned: no caption, or a caption with neither curiosity tags nor scroll-stopper tags. Rows that already have a caption and tags are not scanned and are not sent through captioning. It does not add new thumbnails. Its summary reports how many were captioned and how many not-fully-captioned thumbnails remain.
- **Add new thumbnails** (`.github/workflows/thumbnail-search-add-thumbnails.yml`) runs `python -m thumbnail_search add-thumbnails --limit 5000`. It finds new thumbnails from tracked and favorite channels and indexes them. Newly indexed rows stay uncaptioned (no caption and no tags). Captioning happens later in Caption uncaptioned thumbnails. It does not caption, so it does not need `GEMINI_API_KEY` or the fallback provider keys. It does not caption the older uncaptioned backlog, and it does not use a separate stored queue for uncaptioned thumbnails. The pending-upload queue remains for uploads waiting on views. Its summary reports how many were added and how many new uploads remain.
- **Label Shorts and long-form** (`.github/workflows/thumbnail-search-label-shorts.yml`) runs `python -m thumbnail_search backfill-shorts`. It labels indexed thumbnails whose `is_short` flag is still unknown. Pass the workflow's force option to recheck rows that already have a flag. It does not caption, embed, or rebuild the index, and it does not need `GEMINI_API_KEY`. Run it only after captioning finishes.

Each run checks out this repository, reads credentials from GitHub secrets, and writes to the existing R2 index named by `THUMBNAIL_LANCEDB_URI`. Captioning skips rows that already have a caption and tags, so a stopped run can resume on the next start. Each caption run is capped at 2,000 thumbnails. If more than 2,000 remain, the run stops at 2,000 and reports how many are left. Each job records its start time and stops starting new captions or new indexes 20 minutes before the 6-hour timeout. It then writes any finished caption batch that has not been saved yet and exits successfully. Caption jobs report how many thumbnails were added, how many were captioned, and how many remain. The add job reports how many were added and how many remain. The GitHub runner does not keep the local pending-upload file between runs. Uploads still present in a channel RSS feed are rediscovered on the next add run.

Add these GitHub repository secrets before the first run. Do not commit the values, and do not print or log them.

Required for the caption workflows:

- `GEMINI_API_KEY`
- `R2_ACCOUNT_ID`
- `R2_ACCESS_KEY_ID`
- `R2_SECRET_ACCESS_KEY`
- `THUMBNAIL_LANCEDB_URI`

Required for Add, Label Shorts, and Prune (R2 only; no caption keys):

- `R2_ACCOUNT_ID`
- `R2_ACCESS_KEY_ID`
- `R2_SECRET_ACCESS_KEY`
- `THUMBNAIL_LANCEDB_URI`

Optional caption fallbacks, used by the two caption workflows. If one of these secrets is missing, that provider is skipped and the job continues:

- `GROQ_API_KEY`
- `NVIDIA_API_KEY`
- `OPENROUTER_API_KEY`

The data workflows set `R2_REGION=auto`. Caption jobs fail if any of the five required caption secrets is missing. Add, Label Shorts, and Prune fail if any of the four R2 secrets is missing. R2 and AI keys are set only on the secret-check and final command steps, not on checkout, setup, cache, or pip install. Secret values are not echoed.

A separate **CI** workflow (`.github/workflows/ci.yml`) runs the test suite on pushes and pull requests. It does not use R2 or AI secrets and does not write to R2 or Supabase.

The daily schedule is present only as a comment and stays off. Leave it off until the captioning run on Eshan's Mac finishes, because only one writer should touch the R2 index at a time. Do not start a manual cloud run while that Mac captioning job is still writing, and do not start these cloud jobs at the same time. GitHub scheduled workflows run only from the default branch (`main`), so daily runs start only after a merge Eshan approves, and only after a schedule is enabled.

This job does not create Cloudflare resources. It uses the existing R2 index.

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


Captioning runs `THUMBNAIL_CAPTION_WORKERS` (default 8) thumbnails in parallel, with per-provider concurrency caps (Gemini 4, NVIDIA 4, Groq 2, OpenRouter 1), parallel download prefetch, and write batches of 64. Unfinished rows are selected with a LanceDB-side filter instead of scanning the whole table, and rows that already have a caption but no tags use a cheaper tags-only prompt that preserves the existing caption.

## Caption everything: keys, loop, shards

Multiple API keys per provider rotate round-robin; a 429 rotates to the next key for the same model before falling through the chain, and the circuit breaker is per key+model. Configure any mix of:

- Base: `GEMINI_API_KEY`, `GROQ_API_KEY`, `NVIDIA_API_KEY`, `OPENROUTER_API_KEY`, `CEREBRAS_API_KEY`, `CLOUDFLARE_API_TOKEN` (+ `CLOUDFLARE_ACCOUNT_ID`)
- Numbered: `<NAME>_2` ... `<NAME>_10` (e.g. `GEMINI_API_KEY_2`)
- Comma list: `<NAME>S` (e.g. `GEMINI_API_KEYS=key1,key2,key3`)

New providers in the chain: Cerebras `qwen-3.8-27b` (vision, very fast; free trial needs a verified payment method, $5 credit/30 days) and Cloudflare Workers AI `@cf/qwen/qwen3.8-27b` (10,000 free neurons/day/account, no card). Both are skipped automatically when their keys are not set.

`caption-uncaptioned --until-done` keeps captioning batches until nothing remains, the job deadline approaches, or a pass makes no progress. `--shard 0/4` captions only that quarter of the backlog (hash of video_id) for parallel jobs; each shard writes disjoint rows. Targets are ordered by outlier score descending. Rows with a caption that fail to produce tags 3 times (`caption_attempts`) are accepted as caption-only done.
