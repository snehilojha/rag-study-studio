"""Embedding generation helpers."""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import List

import numpy as np
from sentence_transformers import SentenceTransformer

from config import settings

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _load_model() -> SentenceTransformer:
    """Load model once and cache. Called lazily on first embed."""
    logger.info("Loading embedding model: %s", settings.EMBEDDING_MODEL)
    model = SentenceTransformer(settings.EMBEDDING_MODEL)
    logger.info("Embedding model loaded. Vector dim: %d", model.get_embedding_dimension())
    return model


def embed_texts(texts: List[str], batch_size: int = 32) -> List[List[float]]:
    """
    Embed a list of texts. Returns list of float vectors (Qdrant-compatible).

    Args:
        texts: List of strings to embed.
        batch_size: Passed to sentence-transformers encode(). 32 is safe for CPU.

    Returns:
        List of vectors, same order as input.
    """
    if not texts:
        return []

    model = _load_model()

    embeddings: np.ndarray = model.encode(
        texts,
        batch_size=batch_size,
        show_progress_bar=False,
        normalize_embeddings=True,  # cosine similarity via dot product — required for Qdrant cosine
        convert_to_numpy=True,
    )

    return embeddings.tolist()

# get the text the model wants in front of the question
def get_query_prefix() -> str:
    return _load_model().prompts.get('query',"")

def embed_query(text: str) -> List[float]:
    """
    Embed a single query string. Thin wrapper around embed_texts.

    Args:
        text: Query string.

    Returns:
        Single vector as a list of floats.
    """
    results = embed_texts([get_query_prefix() + text])
    return results[0]


@lru_cache(maxsize=1)
def get_tokenizer():
    """Return a *fast* tokenizer for the embedding model.

    The chunker counts tokens with this, so a configured chunk size is the size
    the model actually sees rather than a proxy for it. It must be the fast
    variant: the chunker needs `return_offsets_mapping` to slice the book's
    original text. Decoding token ids back to text instead would store the
    tokenizer's reconstruction — lowercased, with punctuation respaced — which
    is what then gets shown in citations and fed to the LLM.
    """
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(settings.EMBEDDING_MODEL, use_fast=True)
    if not tokenizer.is_fast:
        raise RuntimeError(
            f"{settings.EMBEDDING_MODEL} has no fast tokenizer; the chunker needs "
            "offset mapping to preserve the source text."
        )
    return tokenizer


def get_max_seq_length() -> int:
    """Tokens the model accepts per input, before special tokens."""
    return _load_model().max_seq_length


def get_embedding_dim() -> int:
    """Return the output dimension of the loaded model."""
    return _load_model().get_embedding_dimension()


def unload_model():
    """Unload model after job is done."""
    logger.info("Unloading embedding model from memory.")
    _load_model.cache_clear()