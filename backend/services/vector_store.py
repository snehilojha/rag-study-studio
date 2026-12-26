"""Vector store helpers."""

from __future__ import annotations

import logging
import uuid
from functools import lru_cache
from typing import List, Optional

from qdrant_client import QdrantClient
from qdrant_client.http import models as qdrant_models

from config import settings
from services.embedder import get_embedding_dim

logger = logging.getLogger(__name__)

COLLECTION_NAME = "book_chunks"
PREFETCH_MULTIPLIER = 2
KEYWORD_MODEL = "Qdrant/bm25"
SEARCH_MODES = ("hybrid", "dense", "sparse")
# How the meaning and keyword lists are merged into one. "rrf" scores by position,
# so chunks often tie and Qdrant returns ties in no fixed order. "dbsf" scales each
# list's scores and adds them; those rarely tie, so a question gets the same results
# on every run.
FUSIONS = {"rrf": qdrant_models.Fusion.RRF, "dbsf": qdrant_models.Fusion.DBSF}
DEFAULT_FUSION = "dbsf"

_CHUNK_ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "rag_powered_study_tool/book_chunks")

# same book, same position, same chunk settings gets same id every time
def chunk_point_id(book_id: int, chapter_id: int, chunk_index: int,
                   chunk_size: int, chunk_overlap: int) -> str:
    """Same chunk, same chunking settings -> same ID, every run."""
    name = f"{book_id}:{chapter_id}:{chunk_index}:{chunk_size}:{chunk_overlap}"
    return str(uuid.uuid5(_CHUNK_ID_NAMESPACE, name))



# opens the door and keeps the door open
@lru_cache(maxsize=1)
def _get_client() -> QdrantClient:
    """Create Qdrant client once and cache."""
    logger.info("Connecting to Qdrant at %s", settings.QDRANT_URL)
    return QdrantClient(
        url=settings.QDRANT_URL,
        api_key=settings.QDRANT_API_KEY,
    )


# turns text into word ids and weights for keyword search
@lru_cache(maxsize=1)
def _keyword_model():
    """Load the BM25 word counter once and cache."""
    from fastembed import SparseTextEmbedding
    logger.info("Loading keyword model: %s", KEYWORD_MODEL)
    return SparseTextEmbedding(KEYWORD_MODEL)


def keyword_vectors(texts: List[str]) -> List[qdrant_models.SparseVector]:
    """Word lists for chunks: each word weighted by how often it appears."""
    return [
        qdrant_models.SparseVector(indices=e.indices.tolist(), values=e.values.tolist())
        for e in _keyword_model().embed(texts)
    ]


def keyword_query(text: str) -> qdrant_models.SparseVector:
    """Word list for a question: each word counts once. Qdrant adds the IDF weight."""
    e = next(iter(_keyword_model().query_embed(text)))
    return qdrant_models.SparseVector(indices=e.indices.tolist(), values=e.values.tolist())



# check if the collection already exists
def collection_exists() -> bool:
    """Return True if the book_chunks collection already exists."""
    client = _get_client()
    existing = [c.name for c in client.get_collections().collections]
    return COLLECTION_NAME in existing

# if not, then makes one
def create_collection() -> None:
    """
    Create the book_chunks collection if it doesn't exist.
    Vector size is read from the embedding model — no hardcoding.
    Uses cosine distance (vectors are pre-normalized in embedder.py).
    Sparse vector config added for BM25 hybrid search.
    """
    if collection_exists():
        logger.info("Collection '%s' already exists. Skipping creation.", COLLECTION_NAME)
        return

    dim = get_embedding_dim()
    client = _get_client()

    client.create_collection(
        collection_name=COLLECTION_NAME,
        vectors_config=qdrant_models.VectorParams(
            size=dim,
            distance=qdrant_models.Distance.COSINE,
        ),
        sparse_vectors_config={
            "bm25": qdrant_models.SparseVectorParams(
                modifier=qdrant_models.Modifier.IDF,  # IDF weighting for BM25
            )
        },
    )
    logger.info("Created collection '%s' with dim=%d.", COLLECTION_NAME, dim)


# puts the points on the map
def upsert_chunks(
    book_id: int,
    chapter_id: int,
    texts: List[str],
    vectors: List[List[float]],
    page_numbers: List[int],
    chunk_indices: List[int],
    page_starts: Optional[List[List[dict]]] = None,
    chunk_type: str = "chapter",
    chunk_size: Optional[int] = None,
    chunk_overlap: Optional[int] = None,
) -> None:
    """
    Upsert a batch of chunks into Qdrant.

    Each point stores:
      - dense vector (from embedder)
      - sparse vector (BM25 word list from keyword_vectors; Qdrant adds IDF)
      - payload: text, book_id, chapter_id, page_number, page_starts, chunk_index,
        chunk_type, chunk_size, chunk_overlap

    Point ids are deterministic (see chunk_point_id), so re-upserting the same
    chunks overwrites them rather than adding duplicates.

    Args:
        book_id: DB id of the book.
        chapter_id: DB id of the chapter.
        texts: Raw chunk texts (used for BM25 and stored in payload).
        vectors: Dense embeddings from embed_texts().
        page_numbers: Page each chunk starts on.
        chunk_indices: Position of each chunk within its chapter.
        page_starts: Per chunk, where each page begins in its text, e.g.
            [{"start": 0, "page": 111, "label": "93"}, {"start": 1532, "page": 112, "label": "94"}].
            "label" is the number printed on the page. Defaults to one entry for
            the chunk's first page, labelled with its position.
        chunk_type: "chapter" (Phase 1) or "topic" (Phase 2).
        chunk_size: Tokens per chunk these were cut with. Defaults to settings.CHUNK_SIZE.
        chunk_overlap: Token overlap they were cut with. Defaults to settings.CHUNK_OVERLAP.
    """
    if not texts:
        return

    size = chunk_size if chunk_size is not None else settings.CHUNK_SIZE
    overlap = chunk_overlap if chunk_overlap is not None else settings.CHUNK_OVERLAP

    client = _get_client()

    sparse_vectors = keyword_vectors(texts)

    if page_starts is None:
        page_starts = [[{"start": 0, "page": page, "label": str(page)}] for page in page_numbers]

    points = []
    for text, vector, sparse, page, idx, starts in zip(
        texts, vectors, sparse_vectors, page_numbers, chunk_indices, page_starts
    ):
        points.append(
            qdrant_models.PointStruct(
                id=chunk_point_id(book_id, chapter_id, idx, size, overlap),
                vector={
                    "": vector,          # default dense vector (unnamed = primary)
                    "bm25": sparse,
                },
                payload={
                    "text": text,
                    "book_id": book_id,
                    "chapter_id": chapter_id,
                    "page_number": page,
                    "page_starts": starts,
                    "chunk_index": idx,
                    "chunk_type": chunk_type,
                    "chunk_size": size,
                    "chunk_overlap": overlap,
                },
            )
        )

    client.upsert(collection_name=COLLECTION_NAME, points=points)
    logger.info(
        "Upserted %d chunks for book_id=%d, chapter_id=%d.",
        len(points), book_id, chapter_id,
    )


# Search the map and hand back the points
def search_chunks(
    query_vector: List[float],
    query_text: str,
    book_id: Optional[int] = None,
    top_k: Optional[int] = None,
    mode: str = "hybrid",
    fusion: str = DEFAULT_FUSION,
) -> List[dict]:
    """
    Hybrid search: dense (cosine) + sparse (BM25), merged by `fusion`.
    Filters by book_id if provided.

    Args:
        query_vector: Dense embedding of the query from embed_query().
        query_text: The question as plain text, without the query prefix.
        book_id: If set, restrict results to this book.
        top_k: Number of results. Defaults to settings.RAG_TOP_K.
        mode: "hybrid" (both), "dense" (meaning only) or "sparse" (keywords only).
        fusion: how the two lists are merged, "dbsf" (by scaled score) or "rrf" (by position).

    Returns:
        List of payload dicts, ordered by relevance score descending.
        Each dict includes 'text', 'book_id', 'chapter_id', 'page_number', 'score',
        and 'page_starts' (missing on chunks saved before it was added).
    """
    if mode not in SEARCH_MODES:
        raise ValueError(f"mode must be one of {SEARCH_MODES}, got {mode!r}")
    if fusion not in FUSIONS:
        raise ValueError(f"fusion must be one of {tuple(FUSIONS)}, got {fusion!r}")

    client = _get_client()
    k = top_k or settings.RAG_TOP_K

    payload_filter = None
    if book_id is not None:
        payload_filter = qdrant_models.Filter(
            must=[
                qdrant_models.FieldCondition(
                    key="book_id",
                    match=qdrant_models.MatchValue(value=book_id),
                )
            ]
        )

    # Dense leg
    dense_leg = qdrant_models.Prefetch(
        query=query_vector,
        using="",           # default dense vector
        limit=k * PREFETCH_MULTIPLIER,        # over-fetch before fusion
    )
    # Sparse leg
    sparse_leg = qdrant_models.Prefetch(
        query=keyword_query(query_text),
        using="bm25",
        limit=k * PREFETCH_MULTIPLIER,
    )
    legs = {"hybrid": [dense_leg, sparse_leg], "dense": [dense_leg], "sparse": [sparse_leg]}

    results = client.query_points(
        collection_name=COLLECTION_NAME,
        prefetch=legs[mode],
        query=qdrant_models.FusionQuery(fusion=FUSIONS[fusion]),
        limit=k,
        query_filter=payload_filter,
        with_payload=True,
    ).points

    output = []
    for point in results:
        payload = point.payload or {}
        payload['id'] = point.id
        payload["score"] = point.score
        output.append(payload)

    return output

# Delete
def delete_book_chunks(book_id: int) -> None:
    """
    Delete all chunks belonging to a book from Qdrant.
    Called when a book is deleted from the DB.

    Args:
        book_id: DB id of the book to remove.
    """
    client = _get_client()

    client.delete(
        collection_name=COLLECTION_NAME,
        points_selector=qdrant_models.FilterSelector(
            filter=qdrant_models.Filter(
                must=[
                    qdrant_models.FieldCondition(
                        key="book_id",
                        match=qdrant_models.MatchValue(value=book_id),
                    )
                ]
            )
        ),
    )
    logger.info("Deleted all chunks for book_id=%d from Qdrant.", book_id)