"""Study content — written by the LLM from the topic's own text in the book."""

import json
import logging

from sqlmodel import Session

from models import Chapter, ConceptEdge, EdgeType, Topic
from services.llm_client import get_llm_client, parse_json as _parse_json
from services.cache import get_cache, set_cache
from services.vector_store import search_chunks
from services.embedder import embed_query
from prompts.theory import THEORY_SYSTEM, theory_user
from prompts.practical import PRACTICAL_SYSTEM, practical_user
from prompts.connections import CONNECTIONS_SYSTEM, connections_user
from services.reranker import rerank
from services.sections import section_text

logger = logging.getLogger(__name__)

# Number of chunks to search for when a topic's own text can't be read
TOP_K = 6

# A topic with fewer words than this has nothing to explain ("Continue reading in
# Chapter 15!"), and the LLM fills the space by making things up. Its own words are
# shown instead.
MIN_LESSON_WORDS = 30


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cache_key(content_type: str, book_id: int, topic_id: int) -> str:
    """Build a deterministic cache key for a topic's generated content."""
    return f"{content_type}:book_{book_id}:topic_{topic_id}"


def _topic_context(topic: Topic, book_id: int) -> list[str]:
    """What a lesson is written from: the topic's own text, from its heading to the next one.

    Searching the book for the title instead mixes in other topics, and several
    topics can share a title. It is only the fallback.
    """
    try:
        text = section_text(topic.chapter.book.file_path, topic.title, topic.start_page)
    except Exception:
        logger.exception("Could not read topic %d from its PDF", topic.id)
        text = ""
    if text:
        return [text]
    logger.warning("No text of its own for topic %d (%s), searching the book instead.", topic.id, topic.title)
    return _retrieve_chunks(topic, book_id)


def _too_short(topic: Topic, context: list[str]) -> str:
    """The topic's words without its title, if there are too few for a lesson, else ""."""
    body = " ".join(" ".join(context).split()).removeprefix(" ".join(topic.title.split())).strip()
    return body if len(body.split()) < MIN_LESSON_WORDS else ""


def _retrieve_chunks(topic: Topic, book_id: int) -> list[str]:
    """Embed topic title and retrieve relevant chunks from Qdrant."""
    query_vector = embed_query(topic.title)

    results = search_chunks(
        query_vector=query_vector,
        query_text=topic.title,
        book_id=book_id,
        top_k=TOP_K,
    )
    return [c["text"] for c in rerank(topic.title, results)]
    
def _get_topic_with_book(topic_id: int, session: Session) -> tuple[Topic, int]:
    """Fetch topic and resolve its book_id via chapter relationship."""
    topic = session.get(Topic, topic_id)
    if not topic:
        raise ValueError(f"Topic {topic_id} not found")
    chapter = topic.chapter
    if not chapter:
        raise ValueError(f"Topic {topic_id} has no associated chapter")
    return topic, chapter.book_id


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def get_theory(topic_id: int, session: Session) -> dict:
    """
    Retrieve theory content for a topic.

    Flow: cache check → the topic's text → LLM generation → cache store.

    Args:
        topic_id: DB id of the topic.
        session: Active DB session.

    Returns:
        Parsed JSON dict with keys: explanation, key_points, definitions.
    """
    topic, book_id = _get_topic_with_book(topic_id, session)
    key = _cache_key("theory", book_id, topic_id)
    cached = get_cache(key)
    if cached:
        logger.info("Cache hit: %s", key)
        return json.loads(cached)

    chunks = _topic_context(topic, book_id)
    if short := _too_short(topic, chunks):
        return {"explanation": short, "key_points": [], "definitions": []}

    llm = get_llm_client()
    raw = llm.generate(
        system=THEORY_SYSTEM,
        user=theory_user(topic.title, chunks),
        temperature=0.3,
    )

    try:
        result = _parse_json(raw)
    except (json.JSONDecodeError, ValueError) as e:
        logger.error("Failed to parse theory response for topic %d: %s", topic_id, e)
        raise RuntimeError(f"LLM returned invalid JSON for theory: {e}") from e

    set_cache(key, json.dumps(result), book_id=book_id)
    return result


def get_practical(topic_id: int, session: Session) -> dict:
    """
    Retrieve practical content for a topic.

    Flow: cache check → the topic's text → LLM generation → cache store.

    Args:
        topic_id: DB id of the topic.
        session: Active DB session.

    Returns:
        Parsed JSON dict with keys: overview, examples, tips.
    """
    topic, book_id = _get_topic_with_book(topic_id, session)
    key = _cache_key("practical", book_id, topic_id)
    cached = get_cache(key)
    if cached:
        logger.info("Cache hit: %s", key)
        return json.loads(cached)

    chunks = _topic_context(topic, book_id)
    if short := _too_short(topic, chunks):
        return {"overview": short, "examples": [], "tips": []}

    llm = get_llm_client()
    raw = llm.generate(
        system=PRACTICAL_SYSTEM,
        user=practical_user(topic.title, chunks),
        temperature=0.4,
    )

    try:
        result = _parse_json(raw)
    except (json.JSONDecodeError, ValueError) as e:
        logger.error("Failed to parse practical response for topic %d: %s", topic_id, e)
        raise RuntimeError(f"LLM returned invalid JSON for practical: {e}") from e

    set_cache(key, json.dumps(result), book_id=book_id)
    return result


def get_connections(topic_id: int, session: Session) -> list:
    """
    Retrieve concept graph connections for a topic.

    Flow: cache check → fetch sibling topics from same book → LLM validation
    → resolve titles to IDs → persist to ConceptEdge table → cache store.

    Args:
        topic_id: DB id of the topic.
        session: Active DB session.

    Returns:
        List of validated connection dicts with keys:
        source_topic, source_topic_id, target_topic, target_topic_id,
        relationship, valid, reason.
    """
    topic, book_id = _get_topic_with_book(topic_id, session)
    key = _cache_key("connections", book_id, topic_id)
    cached = get_cache(key)
    if cached:
        logger.info("Cache hit: %s", key)
        return json.loads(cached)

    candidate_topics = _extract_candidate_topics(topic, session)

    if not candidate_topics:
        logger.info("No candidates found for topic %d — returning empty connections", topic_id)
        return []

    title_to_id: dict[str, int] = {t.title: t.id for t in candidate_topics}

    candidates = [
        {"source_topic": topic.title, "target_topic": t.title}
        for t in candidate_topics
    ]

    llm = get_llm_client()
    raw = llm.generate(
        system=CONNECTIONS_SYSTEM,
        user=connections_user(candidates),
        temperature=0.2,
    )

    try:
        result = _parse_json(raw)
    except (json.JSONDecodeError, ValueError) as e:
        logger.error("Failed to parse connections response for topic %d: %s", topic_id, e)
        raise RuntimeError(f"LLM returned invalid JSON for connections: {e}") from e

    # Resolve titles to IDs, persist to DB, build enriched output
    from sqlmodel import select as sa_select

    enriched: list[dict] = []
    for conn in result:
        if not conn.get("valid"):
            continue

        tgt_title = conn.get("target_topic", "")
        tgt_id = title_to_id.get(tgt_title)
        if tgt_id is None:
            logger.warning("Could not resolve target topic '%s' to an ID — skipping", tgt_title)
            continue

        rel = conn.get("relationship", "")
        try:
            edge_type = EdgeType(rel)
        except ValueError:
            logger.warning("Unknown relationship type '%s' — skipping", rel)
            continue

        # Persist edge if it doesn't already exist (check both directions)
        existing = session.exec(
            sa_select(ConceptEdge).where(
                (
                    (ConceptEdge.source_topic_id == topic.id) &
                    (ConceptEdge.target_topic_id == tgt_id)
                ) | (
                    (ConceptEdge.source_topic_id == tgt_id) &
                    (ConceptEdge.target_topic_id == topic.id)
                )
            )
        ).first()

        if not existing:
            session.add(ConceptEdge(
                source_topic_id=topic.id,
                target_topic_id=tgt_id,
                edge_type=edge_type,
            ))

        enriched.append({
            **conn,
            "source_topic_id": topic.id,
            "target_topic_id": tgt_id,
        })

    session.commit()

    set_cache(key, json.dumps(enriched), book_id=book_id)
    return enriched


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _extract_candidate_topics(
    current_topic: Topic,
    session: Session,
) -> list[Topic]:
    """
    Find other topics from the same book that are candidates for conceptual
    connections with the current topic. Returns Topic objects so callers have
    both titles and IDs available.
    """
    from sqlmodel import select

    chapter = current_topic.chapter
    if not chapter:
        return []

    book_chapters = session.exec(
        select(Chapter).where(Chapter.book_id == chapter.book_id)
    ).all()

    candidates: list[Topic] = []
    for ch in book_chapters:
        for t in ch.topics:
            if t.id != current_topic.id:
                candidates.append(t)

    return candidates