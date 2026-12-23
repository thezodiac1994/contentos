"""Have we said this before? Cosine similarity of local MiniLM embeddings (below 0.75 passes)."""
from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from functools import lru_cache

import numpy as np

from contentos.db import ROOT

MAX_COSINE = 0.75
MODEL = "sentence-transformers/all-MiniLM-L6-v2"
Embedder = Callable[[Sequence[str]], np.ndarray]


@lru_cache(maxsize=1)
def _model():
    from fastembed import TextEmbedding

    return TextEmbedding(MODEL, cache_dir=os.environ.get("CONTENTOS_MODEL_DIR", str(ROOT / ".models")), threads=2)


def minilm(texts: Sequence[str]) -> np.ndarray:
    return np.array(list(_model().embed(list(texts))))


def _chunks(text: str, words: int = 150) -> list[str]:
    """MiniLM truncates long input, so a script is embedded as the mean of its chunks."""
    parts = text.split()
    return [" ".join(parts[i:i + words]) for i in range(0, len(parts), words)] or [""]


def embed_document(text: str, embed: Embedder = minilm) -> np.ndarray:
    vector = embed(_chunks(text)).mean(axis=0)
    return vector / (np.linalg.norm(vector) or 1)


def max_cosine(draft: str, previous: Sequence[str], embed: Embedder = minilm) -> float:
    if not previous:
        return 0.0
    mine = embed_document(draft, embed)
    return float(max(mine @ embed_document(p, embed) for p in previous))
