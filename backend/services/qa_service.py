"""Q&A service — answer free-form questions using RAG."""

from __future__ import annotations

import json
import logging
import re
from typing import Optional

from sqlmodel import Session

from models import Book, Topic
from services.llm_client import get_llm_client
from services.vector_store import search_chunks
from services.embedder import embed_query
from services.reranker import rerank as _rerank
from prompts.qa import QA_SYSTEM, qa_user
from prompts.query_rewrite import QUERY_REWRITE_SYSTEM, query_rewrite_user

logger = logging.getLogger(__name__)

# Small collection: over-fetch moderately then rerank sharply
_RETRIEVE_TOP_K = 12
_RERANK_TOP_K = 5


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_json(raw: str) -> dict | list:
    """Strip markdown fences and parse JSON from LLM response."""
    cleaned = re.sub(r"```(?:json)?\s*|\s*```", "", raw).strip()
    return json.loads(cleaned)


# One or more chunk markers like [2], [2, 3] or [2][3], with the spaces before them.
# Not straight after a letter, digit, ] or ), so `v[1]` is left alone; code in
# backticks is skipped entirely (see _CODE), so `x = [1, 2]` is too.
_MARKERS = re.compile(r"[ \t]*(?<![\w\])])(?:\[\d+(?:\s*,\s*\d+)*\])+")
_CODE = re.compile(r"(```.*?```|`[^`\n]*`)", re.DOTALL)
_EXCERPT_CHARS = 200


_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})


def _normalise_with_positions(text: str) -> tuple[str, list[int]]:
    """Lowercase, straight quotes, single spaces, and where each character came from in `text`."""
    out: list[str] = []
    came_from: list[int] = []
    for i, ch in enumerate(text.translate(_QUOTES)):
        if ch.isspace():
            if out and out[-1] == " ":
                continue
            ch = " "
        for low in ch.lower():
            out.append(low)
            came_from.append(i)
    return "".join(out), came_from


def _normalise(text: str) -> str:
    """Lowercase, straight quotes, single spaces: for checking a quote is really in a chunk."""
    return _normalise_with_positions(text)[0].strip(" .\"'")


def _find_quote(quote: str, chunk_text: str) -> int | None:
    """Where the model's quote starts in the chunk, or None if it isn't really there."""
    wanted = _normalise(quote)
    if not wanted:
        return None
    text, came_from = _normalise_with_positions(chunk_text)
    at = text.find(wanted)
    return came_from[at] if at >= 0 else None


def _opening(chunk_text: str) -> str:
    """The chunk's opening, for when the model's quote can't be used."""
    opening = re.sub(r"\s+", " ", chunk_text).strip()
    return opening if len(opening) <= _EXCERPT_CHARS else opening[:_EXCERPT_CHARS].rstrip() + "…"


def _page_at(chunk: dict, position: int) -> tuple[int, str]:
    """The PDF page and the printed page number at a character position in a chunk.

    Chunks saved before page_starts existed only know their first page, and show
    its position as the printed number.
    """
    page = int(chunk["page_number"])
    label = str(page)
    for start in chunk.get("page_starts") or []:
        if int(start["start"]) > position:
            break
        page, label = int(start["page"]), str(start.get("label") or start["page"])
    return page, label


def _build_citations(result: dict, chunks: list[dict]) -> dict:
    """Turn the chunk numbers the model used into citations built from the chunks.

    The model only says which numbered chunks it used. Page, chapter, book and the
    excerpt come from the chunk itself, so a citation can't point anywhere the model
    wasn't shown. The page is the one the quote is on, since a chunk can run onto
    the next page, and it is shown as the number printed on that page. Numbers
    outside 1..len(chunks) are dropped.
    """
    answer = str(result.get("answer", ""))
    quotes: dict[int, str] = {}
    for source in result.get("sources") or []:
        try:
            quotes.setdefault(int(source.get("chunk")), str(source.get("quote") or ""))
        except (AttributeError, TypeError, ValueError):
            continue

    parts = _CODE.split(answer)  # even items are prose, odd items are code
    marked = [int(d) for part in parts[::2] for m in _MARKERS.findall(part) for d in re.findall(r"\d+", m)]
    used: list[int] = []  # chunk numbers in order of first use
    for n in marked + list(quotes):
        if n not in used:
            used.append(n)
    dropped = [n for n in used if not 1 <= n <= len(chunks)]
    if dropped:
        logger.warning("Answer cited chunks %s but only %d were given; dropped them.", dropped, len(chunks))

    by_chunk: dict[int, dict] = {}  # chunk number -> its citation, in order of first use
    for n in used:
        if not 1 <= n <= len(chunks):
            continue
        chunk = chunks[n - 1]
        quote = quotes.get(n, "")
        at = _find_quote(quote, chunk["text"])
        if quote and at is None:
            logger.info("Quote not found in its chunk, using the chunk's opening instead: %r", quote[:80])
        page, label = _page_at(chunk, at or 0)
        by_chunk[n] = {
            "text": quote.strip() if at is not None else _opening(chunk["text"]),
            "page_number": page,
            "page_label": label,
            "chapter_id": int(chunk["chapter_id"]),
            "book_id": int(chunk["book_id"]),
        }

    def to_pages(match: re.Match) -> str:
        labels: list[str] = []
        for n in (int(d) for d in re.findall(r"\d+", match.group(0))):
            if n in by_chunk and by_chunk[n]["page_label"] not in labels:
                labels.append(by_chunk[n]["page_label"])
        return f" (p. {', '.join(labels)})" if labels else ""

    parts[::2] = [_MARKERS.sub(to_pages, part) for part in parts[::2]]
    return {"answer": "".join(parts), "citations": list(by_chunk.values())}


def _rewrite_query(
    question: str,
    topic_context: str | None = None,
) -> str:
    """
    Rewrite the user's raw question into a standalone search query.

    Handles ambiguous phrasing like "how does the thing from chapter 3 work"
    by resolving pronouns, adding domain terminology, and producing a
    self-contained query optimal for semantic search.
    """
    llm = get_llm_client()
    raw = llm.generate(
        system=QUERY_REWRITE_SYSTEM,
        user=query_rewrite_user(question, topic_context),
        temperature=0.1,  # low — rewrite, not creative generation
    )

    try:
        result = _parse_json(raw)
        rewritten = result.get("rewritten_query", question)
    except (json.JSONDecodeError, ValueError):
        logger.warning("Query rewrite JSON parse failed — falling back to original question")
        rewritten = question

    if not rewritten.strip():
        rewritten = question

    logger.info("Rewritten: %s", rewritten)
    return rewritten


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def ask_question(
    question: str,
    session: Session,
    *,
    book_id: Optional[int] = None,
    topic_id: Optional[int] = None,
) -> dict:
    """
    Answer a free-form question using RAG.

    Flow:
      1. Rewrite the user's question into a standalone search query (via LLM).
      2. Embed the rewritten query and over-fetch from Qdrant (top 12).
      3. Rerank with cross-encoder for precision (top 5).
      4. Feed the top chunks, numbered, + original question to the LLM.
      5. Build citations from the chunks the answer used, not from the LLM's text.

    Args:
        question: The user's free-form question.
        session: Active DB session.
        book_id: If set, restrict retrieval to this book's content.
        topic_id: If set, gather topic title + summary as additional context.

    Returns:
        A dict with keys:
          - answer (str): The generated answer with inline citations.
          - citations (list[dict]): Each dict has keys: text, page_number (position
            in the PDF), page_label (number printed on the page), chapter_id, book_id.

    Raises:
        ValueError: If book_id is given but the book doesn't exist.
        RuntimeError: If the LLM returns unparseable JSON.
    """
    # --- Validate inputs ---
    if book_id is not None:
        book = session.get(Book, book_id)
        if not book:
            raise ValueError(f"Book {book_id} not found")

    # --- Build topic context ---
    topic_context = None
    if topic_id is not None:
        topic = session.get(Topic, topic_id)
        if topic:
            topic_context = topic.title
            if topic.summary:
                topic_context += f"\nSummary: {topic.summary}"

    # --- Rewrite the query ---
    logger.info("Question:  %s", question)
    rewritten = _rewrite_query(question, topic_context)

    # --- Embed the rewritten query, not the raw question ---
    query_vector = embed_query(rewritten)

    # --- Retrieve from Qdrant (over-fetch) ---
    results = search_chunks(
        query_vector=query_vector,
        query_text=rewritten,
        book_id=book_id,
        top_k=_RETRIEVE_TOP_K,
    )
    logger.info("Found %d chunks, pages %s", len(results), [r["page_number"] for r in results])

    if not results:
        return {
            "answer": "I couldn't find any relevant content in the book to answer your question.",
            "citations": [],
        }

    # --- Rerank with cross-encoder (against the rewritten query) ---
    reranked = _rerank(rewritten, results, top_k=_RERANK_TOP_K)

    logger.info("Kept %d chunks, pages %s", len(reranked), [r["page_number"] for r in reranked])

    # --- Generate answer via LLM (uses original question, not rewritten) ---
    llm = get_llm_client()
    raw = llm.generate(
        system=QA_SYSTEM,
        user=qa_user(question, topic_context, reranked),
        temperature=0.3,
    )

    try:
        result = _parse_json(raw)
    except (json.JSONDecodeError, ValueError) as e:
        logger.error("Failed to parse Q&A response: %s", e)
        raise RuntimeError(f"LLM returned invalid JSON: {e}") from e
    if not isinstance(result, dict):
        raise RuntimeError(f"LLM returned {type(result).__name__}, expected a JSON object")

    cited = _build_citations(result, reranked)
    logger.info("Cited %d chunks, pages %s", len(cited["citations"]), [c["page_number"] for c in cited["citations"]])
    return cited
