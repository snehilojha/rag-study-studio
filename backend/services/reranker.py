"""Reorder the chunks search found, best first.

The cross-encoder reads the question and a text together, which judges a match
better than comparing two embeddings. It has two weak spots here, and rerank()
works around both:

  - A chunk is about 500 tokens and the answer is often a sentence or two of it.
    Given a whole chunk, the model scores what most of it is about, so it reads
    each chunk in short overlapping pieces and the chunk keeps its best piece.
  - A piece can match on words alone. Search compared the question with the whole
    chunk, so its score counts for half.

Measured on 48 questions (2026-12-28): a chunk that answers the question came
first for 27 with whole chunks and the model alone, 37 with search alone, and
41 this way. Larger models did no better. See README.md, "Current scores".
"""

from __future__ import annotations

import logging
from functools import lru_cache
from statistics import fmean, pstdev

from config import settings

logger = logging.getLogger(__name__)

RERANKER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
# Tokens the model reads at a time. Each piece overlaps half of the one before,
# so an answer cut in two by one piece is whole in the next.
PIECE_TOKENS = 256
# How much search's score counts. The rest is the model's.
SEARCH_WEIGHT = 0.5


@lru_cache(maxsize=1)
def _get_reranker():
    """Load cross-encoder once and keep resident."""
    from sentence_transformers import CrossEncoder

    logger.info("Loading reranker model: %s", RERANKER_MODEL)
    return CrossEncoder(RERANKER_MODEL)


def _pieces(text: str, tokenizer) -> list[str]:
    """Cut a text into overlapping pieces of up to PIECE_TOKENS tokens."""
    spans = tokenizer(text, add_special_tokens=False, return_offsets_mapping=True)["offset_mapping"]
    pieces = []
    for start in range(0, max(1, len(spans)), PIECE_TOKENS // 2):
        window = spans[start:start + PIECE_TOKENS]
        pieces.append(text[window[0][0]:window[-1][1]] if window else text)
        if start + PIECE_TOKENS >= len(spans):
            break
    return pieces


def _comparable(scores: list[float]) -> list[float]:
    """Shift and scale scores to mean 0 and spread 1, so two kinds of score can be added."""
    mean, spread = fmean(scores), pstdev(scores)
    return [(s - mean) / spread if spread else 0.0 for s in scores]


def rerank(query: str, chunks: list[dict], top_k: int | None = None) -> list[dict]:
    """
    Reorder chunks by the cross-encoder's score and search's score together.

    Args:
        query: The search query or topic title.
        chunks: Candidate chunks from search_chunks(), each with its 'text' and 'score'.
        top_k: Number of top chunks to return. Defaults to settings.RAG_TOP_K.

    Returns:
        The best top_k chunks, whole, best first. Each gets a 'rerank_score': what
        the cross-encoder gave its best piece.
    """
    if not chunks:
        return []

    k = top_k or settings.RAG_TOP_K

    reranker = _get_reranker()
    pieces = [(i, piece) for i, chunk in enumerate(chunks) for piece in _pieces(chunk["text"], reranker.tokenizer)]
    best = [float("-inf")] * len(chunks)
    for (i, _), score in zip(pieces, reranker.predict([(query, piece) for _, piece in pieces])):
        best[i] = max(best[i], float(score))

    combined = [
        SEARCH_WEIGHT * search + (1 - SEARCH_WEIGHT) * model
        for search, model in zip(_comparable([chunk["score"] for chunk in chunks]), _comparable(best))
    ]
    order = sorted(range(len(chunks)), key=lambda i: combined[i], reverse=True)
    return [{**chunks[i], "rerank_score": best[i]} for i in order[:k]]
