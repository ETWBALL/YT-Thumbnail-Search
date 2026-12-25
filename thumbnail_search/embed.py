from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
import torch
from PIL import Image

from thumbnail_search.config import EMBED_BATCH_SIZE, MODEL_NAME, MODEL_PRETRAINED


class Embedder:
    def __init__(self, model_name: str = MODEL_NAME, pretrained: str = MODEL_PRETRAINED) -> None:
        try:
            import open_clip
        except Exception as exc:
            raise RuntimeError(f"Failed to import OpenCLIP: {exc}") from exc

        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        try:
            model, _, preprocess = open_clip.create_model_and_transforms(
                model_name, pretrained=pretrained
            )
            tokenizer = open_clip.get_tokenizer(model_name)
        except Exception as exc:
            raise RuntimeError(
                f"Failed to load OpenCLIP SigLIP 2 model {model_name} ({pretrained}): {exc}"
            ) from exc

        self.model = model.to(self.device).eval()
        self.preprocess = preprocess
        self.tokenizer = tokenizer
        self.model_name = model_name
        self.pretrained = pretrained

    def embed_images(self, paths: list[Path], batch_size: int = EMBED_BATCH_SIZE) -> np.ndarray:
        vectors: list[np.ndarray] = []
        for start in range(0, len(paths), batch_size):
            batch_paths = paths[start : start + batch_size]
            tensors = []
            for path in batch_paths:
                with Image.open(path) as image:
                    tensors.append(self.preprocess(image.convert("RGB")))
            batch = torch.stack(tensors).to(self.device)
            with torch.no_grad():
                features = self.model.encode_image(batch)
                features = features / features.norm(dim=-1, keepdim=True)
            vectors.append(features.cpu().numpy().astype(np.float32))
        if not vectors:
            return np.zeros((0, 0), dtype=np.float32)
        return np.concatenate(vectors, axis=0)

    def embed_query(self, text: str) -> np.ndarray:
        tokens = self.tokenizer([text]).to(self.device)
        with torch.no_grad():
            features = self.model.encode_text(tokens)
            features = features / features.norm(dim=-1, keepdim=True)
        return features.cpu().numpy().astype(np.float32)[0]


@lru_cache(maxsize=1)
def get_embedder() -> Embedder:
    return Embedder()
