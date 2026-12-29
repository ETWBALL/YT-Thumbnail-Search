from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
DATA_DIR = Path(os.environ.get("THUMBNAIL_DATA_DIR", ROOT / "data"))
LANCEDB_DIR = DATA_DIR / "lancedb"
THUMBNAIL_DIR = DATA_DIR / "thumbnails"
MANIFEST_PATH = DATA_DIR / "index_manifest.json"
CHANNELS_PATH = DATA_DIR / "tracked_channels.json"
PENDING_PATH = DATA_DIR / "pending_uploads.json"
SESSION_DB_PATH = DATA_DIR / "search_sessions.sqlite"
RERANK_CACHE_PATH = DATA_DIR / "rerank_cache.sqlite"
CAPTION_CACHE_PATH = DATA_DIR / "caption_cache.sqlite"

DATASET_ID = "ScriptSmith/sponsorblock-youtube-metadata-2024"
DATASET_CONFIG = "video_metadata"

MODEL_NAME = os.environ.get("THUMBNAIL_MODEL", "ViT-B-16-SigLIP2")
MODEL_PRETRAINED = os.environ.get("THUMBNAIL_PRETRAINED", "webli")
EMBED_DIM = 768

TABLE_NAME = "thumbnails"
THUMBNAIL_URL = "https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"

DEFAULT_TARGET = 3000
MIN_VIDEOS_PER_CHANNEL = 10
OUTLIER_WINDOW = 10
OUTLIER_MIN_OTHERS = 5
SAMPLE_SEED = 10

DOWNLOAD_WORKERS = 16
EMBED_BATCH_SIZE = 16
INDEX_BATCH_SIZE = 32
CAPTION_BATCH_SIZE = int(os.environ.get("THUMBNAIL_CAPTION_BATCH_SIZE", "64"))
CAPTION_WORKERS = int(os.environ.get("THUMBNAIL_CAPTION_WORKERS", "16"))
CAPTION_PREVIOUS_LIMIT = int(os.environ.get("THUMBNAIL_CAPTION_LIMIT", "2000"))
ADD_THUMBNAILS_LIMIT = 5000
BACKFILL_PER_CHANNEL = int(os.environ.get("THUMBNAIL_BACKFILL_PER_CHANNEL", "50"))
DISCOVER_COUNT = int(os.environ.get("THUMBNAIL_DISCOVER_COUNT", "500"))
DISCOVER_MIN_SUBSCRIBERS = int(os.environ.get("THUMBNAIL_DISCOVER_MIN_SUBSCRIBERS", "100000"))
JOB_TIMEOUT_SECONDS = int(os.environ.get("THUMBNAIL_JOB_TIMEOUT_SECONDS", str(6 * 60 * 60)))
JOB_SAVE_RESERVE_SECONDS = int(os.environ.get("THUMBNAIL_JOB_SAVE_RESERVE_SECONDS", str(20 * 60)))
UPLOAD_MAX_BYTES = int(os.environ.get("THUMBNAIL_UPLOAD_MAX_BYTES", str(8 * 1024 * 1024)))

# Candidate pool sizes are deliberately far smaller than the index: at ~2M
# rows the cost is dominated by how many rows we pull back from R2 and rank
# in Python, not by the ANN/FTS lookup itself. 192+192 candidates still
# gives >5x the 36-row first page from each signal for hybrid merging.
VECTOR_CANDIDATES = int(os.environ.get("THUMBNAIL_VECTOR_CANDIDATES", "192"))
TEXT_CANDIDATES = int(os.environ.get("THUMBNAIL_TEXT_CANDIDATES", "192"))
SAVED_RESULT_LIMIT = int(os.environ.get("THUMBNAIL_SAVED_RESULT_LIMIT", "384"))
CHANNEL_RESULT_LIMIT = int(os.environ.get("THUMBNAIL_CHANNEL_RESULT_LIMIT", "5000"))
SEARCH_CACHE_TTL_SECONDS = float(os.environ.get("THUMBNAIL_SEARCH_CACHE_TTL_SECONDS", "60"))
SEARCH_CACHE_MAX_ENTRIES = int(os.environ.get("THUMBNAIL_SEARCH_CACHE_MAX_ENTRIES", "128"))
INDEX_READY_TTL_SECONDS = float(os.environ.get("THUMBNAIL_INDEX_READY_TTL_SECONDS", "60"))
PREWARM = os.environ.get("THUMBNAIL_PREWARM", "1").strip().lower() not in {"0", "false", "no", "off"}
DEFAULT_PAGE_SIZE = 36
MAX_PAGE_SIZE = 48
SEARCH_TTL_SECONDS = int(os.environ.get("THUMBNAIL_SEARCH_TTL_SECONDS", "1800"))
RRF_K = 60
EXACT_TEXT_BOOST = 0.12
TOKEN_TEXT_BOOST = 0.05
CHANNEL_ROUND_ROBIN = True

RERANK_CANDIDATES = int(os.environ.get("THUMBNAIL_RERANK_CANDIDATES", "48"))
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
# Gemma stays in the caption chain. The first model and the fallbacks live in caption.py.
GEMINI_CAPTION_MODEL = "gemma-4-26b-a4b-it"
# Per-attempt timeout. Left at 90s so a slow vision model can finish before the chain moves on.
GEMINI_TIMEOUT_SECONDS = float(os.environ.get("THUMBNAIL_CAPTION_TIMEOUT_SECONDS", "30"))
# Attempts per model. Transient failures use this budget, then the next model is tried.
GEMINI_MAX_RETRIES = 2
GROQ_API_BASE = "https://api.groq.com/openai/v1"
NVIDIA_API_BASE = "https://integrate.api.nvidia.com/v1"
OPENROUTER_API_BASE = "https://openrouter.ai/api/v1"
CEREBRAS_API_BASE = "https://api.cerebras.ai/v1"
RERANK_API_KEY = (
    os.environ.get("THUMBNAIL_RERANK_API_KEY")
    or os.environ.get("THUMBNAIL_VISION_API_KEY")
    or os.environ.get("OPENAI_API_KEY")
)
RERANK_API_BASE = os.environ.get("THUMBNAIL_RERANK_API_BASE", "https://api.openai.com/v1")
RERANK_MODEL = os.environ.get("THUMBNAIL_RERANK_MODEL", "gpt-4o-mini")

API_HOST = os.environ.get("THUMBNAIL_API_HOST", "0.0.0.0")
API_PORT = int(os.environ.get("THUMBNAIL_API_PORT", "8000"))
RSS_INTERVAL_HOURS = float(os.environ.get("THUMBNAIL_RSS_INTERVAL_HOURS", "24"))
OUTLIER_CUTOFF = float(os.environ.get("THUMBNAIL_OUTLIER_CUTOFF", "1.5"))
VIEW_SETTLE_DAYS = int(os.environ.get("THUMBNAIL_VIEW_SETTLE_DAYS", "3"))

THUMBNAIL_LANCEDB_URI = os.environ.get("THUMBNAIL_LANCEDB_URI", "").strip()
R2_ACCOUNT_ID = os.environ.get("R2_ACCOUNT_ID", "").strip()
R2_ACCESS_KEY_ID = os.environ.get("R2_ACCESS_KEY_ID", "").strip()
R2_SECRET_ACCESS_KEY = os.environ.get("R2_SECRET_ACCESS_KEY", "").strip()
R2_REGION = os.environ.get("R2_REGION", "auto").strip() or "auto"
THUMBNAIL_S3_ENDPOINT = os.environ.get("THUMBNAIL_S3_ENDPOINT", "").strip()
THUMBNAIL_S3_ALLOW_HTTP = os.environ.get("THUMBNAIL_S3_ALLOW_HTTP", "").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
VECTOR_INDEX_MIN_ROWS = int(os.environ.get("THUMBNAIL_VECTOR_INDEX_MIN_ROWS", "1000"))
LIKE_FALLBACK_MIN_HITS = int(os.environ.get("THUMBNAIL_LIKE_FALLBACK_MIN_HITS", "3"))
RECALL_SEED = int(os.environ.get("THUMBNAIL_RECALL_SEED", "10"))
VECTOR_NPROBES = int(os.environ.get("THUMBNAIL_VECTOR_NPROBES", "32"))
VECTOR_REFINE_FACTOR = int(os.environ.get("THUMBNAIL_VECTOR_REFINE_FACTOR", "3"))
# Below this many rows a flat exact scan beats IVF_PQ on both latency and
# recall; above it (toward the planned ~2M rows) the ANN index takes over.
VECTOR_EXACT_MAX_ROWS = int(os.environ.get("THUMBNAIL_VECTOR_EXACT_MAX_ROWS", "20000"))
KEEP_THUMBNAILS = os.environ.get("THUMBNAIL_KEEP_THUMBNAILS", "").strip().lower() in {"1", "true", "yes", "on"}
READ_CONSISTENCY_SECONDS = float(os.environ.get("THUMBNAIL_READ_CONSISTENCY_SECONDS", "5"))
VERSION_RETENTION_SECONDS = int(
    os.environ.get(
        "THUMBNAIL_VERSION_RETENTION_SECONDS",
        str(max(SEARCH_TTL_SECONDS * 2, 3600)),
    )
)

FIXED_LABELS = [
    "before/after split",
    "arrow",
    "shocked face",
    "money",
    "chart",
    "text overlay",
    "comparison",
    "close-up face",
    "animal",
    "product shot",
]


def r2_enabled() -> bool:
    return bool(THUMBNAIL_LANCEDB_URI)


def ensure_data_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    THUMBNAIL_DIR.mkdir(parents=True, exist_ok=True)
    if not r2_enabled():
        LANCEDB_DIR.mkdir(parents=True, exist_ok=True)
