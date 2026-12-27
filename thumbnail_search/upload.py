from __future__ import annotations

import tempfile
from pathlib import Path

from PIL import Image

from thumbnail_search.config import DATA_DIR, UPLOAD_MAX_BYTES, ensure_data_dirs

ALLOWED_FORMATS = {
    "JPEG": "jpg",
    "PNG": "png",
    "WEBP": "webp",
}


class UploadError(ValueError):
    """Raised when an uploaded file is missing, too large, or not an allowed image."""

    def __init__(self, message: str, status_code: int = 415, error: str = "unsupported_image_type") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error = error


def detect_image_format(data: bytes) -> str | None:
    if len(data) >= 3 and data[:3] == b"\xff\xd8\xff":
        return "JPEG"
    if len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return "PNG"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    return None


def validate_image_bytes(data: bytes, *, max_bytes: int = UPLOAD_MAX_BYTES) -> str:
    if not data:
        raise UploadError("Upload is empty. Send a JPG, PNG, or WebP image.")
    if len(data) > max_bytes:
        raise UploadError(
            f"Upload is too large. Maximum size is {max_bytes} bytes.",
            status_code=413,
            error="image_too_large",
        )
    detected = detect_image_format(data)
    if detected is None:
        raise UploadError("Upload is not a JPG, PNG, or WebP image.")
    return detected


def save_validated_upload(data: bytes, *, max_bytes: int = UPLOAD_MAX_BYTES) -> Path:
    detected = validate_image_bytes(data, max_bytes=max_bytes)
    ensure_data_dirs()
    upload_dir = DATA_DIR / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    suffix = "." + ALLOWED_FORMATS[detected]
    handle = tempfile.NamedTemporaryFile(prefix="upload-", suffix=suffix, dir=upload_dir, delete=False)
    path = Path(handle.name)
    try:
        handle.write(data)
        handle.close()
        with Image.open(path) as image:
            image.load()
            if image.format not in ALLOWED_FORMATS:
                raise UploadError("Upload is not a JPG, PNG, or WebP image.")
        return path
    except UploadError:
        delete_upload(path)
        raise
    except Exception as exc:
        delete_upload(path)
        raise UploadError("Upload could not be read as a JPG, PNG, or WebP image.") from exc


def delete_upload(path: Path | None) -> None:
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def normalize_upload_image(path: Path) -> Path:
    """Return a thumbnail-shaped copy: white background, 16:9, <=1280px wide.

    Uploads are often screenshots or drafts with transparency. Compositing
    alpha on white (instead of PIL's default black), center-cropping to
    16:9 when the aspect is far off, and downscaling makes the embedding
    comparable to indexed 16:9 thumbnails.
    """
    with Image.open(path) as image:
        image.load()
        if image.mode in {"RGBA", "LA", "PA"} or (
            image.mode == "P" and "transparency" in image.info
        ):
            rgba = image.convert("RGBA")
            background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            image = Image.alpha_composite(background, rgba).convert("RGB")
        else:
            image = image.convert("RGB")

        width, height = image.size
        aspect = width / height if height else 16 / 9
        target = 16 / 9
        if aspect < 1.6 or aspect > 1.95:
            if aspect > target:
                new_width = int(height * target)
                left = (width - new_width) // 2
                image = image.crop((left, 0, left + new_width, height))
            else:
                new_height = int(width / target)
                top = (height - new_height) // 2
                image = image.crop((0, top, width, top + new_height))
        if image.width > 1280:
            image = image.resize(
                (1280, round(image.height * 1280 / image.width)), Image.LANCZOS
            )
        handle = tempfile.NamedTemporaryFile(
            prefix="upload-normalized-", suffix=".jpg", dir=path.parent, delete=False
        )
        normalized = Path(handle.name)
        handle.close()
        image.save(normalized, format="JPEG", quality=92)
        return normalized
