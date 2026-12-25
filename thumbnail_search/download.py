from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx
from PIL import Image
from tqdm import tqdm

from thumbnail_search.config import DOWNLOAD_WORKERS, THUMBNAIL_DIR, THUMBNAIL_URL

MIN_WIDTH = 200
MIN_HEIGHT = 150


def thumbnail_path(video_id: str, directory: Path = THUMBNAIL_DIR) -> Path:
    return directory / f"{video_id}.jpg"


def is_usable_thumbnail(path: Path) -> bool:
    try:
        with Image.open(path) as image:
            width, height = image.size
            image.verify()
        return width >= MIN_WIDTH and height >= MIN_HEIGHT
    except Exception:
        return False


def download_thumbnail(video_id: str, directory: Path = THUMBNAIL_DIR, timeout: float = 20.0) -> Path | None:
    directory.mkdir(parents=True, exist_ok=True)
    dest = thumbnail_path(video_id, directory)
    if dest.exists() and is_usable_thumbnail(dest):
        return dest

    url = THUMBNAIL_URL.format(video_id=video_id)
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            response = client.get(url)
            response.raise_for_status()
            dest.write_bytes(response.content)
    except Exception:
        if dest.exists():
            dest.unlink(missing_ok=True)
        return None

    if not is_usable_thumbnail(dest):
        dest.unlink(missing_ok=True)
        return None
    return dest


def download_thumbnails(
    video_ids: list[str],
    directory: Path = THUMBNAIL_DIR,
    workers: int = DOWNLOAD_WORKERS,
) -> dict[str, Path]:
    found: dict[str, Path] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(download_thumbnail, video_id, directory): video_id for video_id in video_ids}
        for future in tqdm(as_completed(futures), total=len(futures), desc="Downloading thumbnails"):
            video_id = futures[future]
            path = future.result()
            if path is not None:
                found[video_id] = path
    return found
