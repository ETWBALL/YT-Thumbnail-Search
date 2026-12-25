from __future__ import annotations

from functools import lru_cache
from pathlib import Path


class ThumbnailOCR:
    def __init__(self) -> None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception as exc:
            raise RuntimeError(f"Failed to import RapidOCR: {exc}") from exc
        try:
            self.engine = RapidOCR()
        except Exception as exc:
            raise RuntimeError(f"Failed to initialize RapidOCR: {exc}") from exc

    def read(self, path: Path) -> str:
        result, _ = self.engine(str(path))
        if not result:
            return ""
        lines: list[str] = []
        for item in result:
            if len(item) < 2:
                continue
            text = str(item[1]).strip()
            score = float(item[2]) if len(item) > 2 else 1.0
            if text and score >= 0.5:
                lines.append(text)
        return " ".join(lines)


@lru_cache(maxsize=1)
def get_ocr() -> ThumbnailOCR:
    return ThumbnailOCR()
