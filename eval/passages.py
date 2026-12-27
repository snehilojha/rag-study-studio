"""Score search results against passages marked in a book.

A question set marks each passage by its page and its first and last words. Both
the passages and the chunks are looked up in the book's own text, so a chunk is
judged by how much of a passage it holds. Nothing depends on chunk IDs, so the
marks still work when the chunk size changes.

Only the standard library is used here: no models, no Qdrant, no database.
"""

from __future__ import annotations

import math

# "answers": the passage is enough to answer the question by itself.
# "helps": related, but not enough.
ANSWERS, HELPS = 2, 1
GRADES = {"answers": ANSWERS, "helps": HELPS}
# nDCG's usual gain, 2^grade - 1: a full answer is worth three related passages.
GAINS = {ANSWERS: 3, HELPS: 1, 0: 0}

# How much of a passage a chunk must hold to count as holding it. Chunks cut some
# passages in two. Read by hand, chunks with 50-70% of a passage often lacked the
# point of it, while asking for 80% or more leaves some questions with no chunk
# that could ever count.
MIN_SHARE = 0.7

# The app shows the model this many chunks, so the scores stop there too.
TOP = 5
METRICS = ("hit@1", "hit@3", "hit@5", "mrr", "recall@5", "ndcg@5")

# A passage ends on the page it starts on, or on one of the next two.
MAX_PASSAGE_PAGES = 3

Span = tuple[int, int]
NOWHERE: Span = (0, 0)  # a chunk from another book: it shares nothing with any passage


def letters(text: str) -> str:
    """Only letters and digits, lowercase, so spacing and punctuation can't break a match."""
    return "".join(ch.lower() for ch in text if ch.isalnum())


class BookText:
    """A book as one run of letters and digits, with the place each page starts."""

    def __init__(self, pages: list[tuple[int, str]]):
        parts: list[str] = []
        self._starts: dict[int, int] = {}
        length = 0
        for page, text in sorted(pages):
            self._starts[page] = length
            parts.append(letters(text))
            length += len(parts[-1])
        self._text = "".join(parts)

    def _start_of(self, page: int) -> int:
        """Where a page starts, or the end of the book for a page past the last one."""
        return self._starts.get(page, len(self._text))

    def find_passage(self, passage: dict) -> Span:
        """Where a marked passage is. Raises LookupError if it isn't there, or could be two places."""
        page, first, last = passage["page"], letters(passage["from"]), letters(passage["to"])
        page_end = self._start_of(page + 1)
        start = self._text.find(first, self._start_of(page), page_end)
        if not first or start < 0:
            raise LookupError(f"page {page} has no {passage['from']!r}")
        if self._text.find(first, start + 1, page_end) >= 0:
            raise LookupError(f"page {page} has {passage['from']!r} more than once")
        end = self._text.find(last, start, self._start_of(page + MAX_PASSAGE_PAGES))
        if not last or end < 0:
            raise LookupError(f"no {passage['to']!r} after {passage['from']!r} on page {page}")
        return start, end + len(last)

    def find_chunk(self, text: str, page: int) -> Span:
        """Where a chunk that starts on `page` is. Raises LookupError if the book doesn't have it."""
        wanted = letters(text)
        start = self._text.find(wanted, self._start_of(page))
        if not wanted or start < 0:
            raise LookupError(f"the chunk from page {page} isn't in the PDF's text: {text[:60]!r}")
        return start, start + len(wanted)


def share_held(passage: Span, chunks: list[Span]) -> float:
    """The part of a passage (0 to 1) that these chunks hold between them."""
    start, end = passage
    held, reached = 0, start
    for chunk_start, chunk_end in sorted(chunks):
        chunk_start, chunk_end = max(chunk_start, reached), min(chunk_end, end)
        if chunk_end > chunk_start:
            held += chunk_end - chunk_start
            reached = chunk_end
    return held / (end - start)


def grade(chunk: Span, marks: list[tuple[Span, int]]) -> int:
    """The best grade among the passages this one chunk holds, or 0."""
    return max((g for passage, g in marks if share_held(passage, [chunk]) >= MIN_SHARE), default=0)


def _dcg(grades: list[int]) -> float:
    """Gains added up, each counting for less the lower it is in the list."""
    return sum(GAINS[g] / math.log2(rank + 1) for rank, g in enumerate(grades, start=1))


def first_answer(grades: list[int]) -> int | None:
    """The rank (from 1) of the first chunk that answers the question by itself."""
    return grades.index(ANSWERS) + 1 if ANSWERS in grades else None


def score(ranked: list[Span], marks: list[tuple[Span, int]], book_grades: list[int]) -> dict[str, float]:
    """Scores for one question's ranked chunks.

    Args:
        ranked: Where each found chunk is in the book, best first.
        marks: The question's passages as (where it is, grade).
        book_grades: The grade of every chunk in the book, which says what the
            best possible list would have looked like.

    hit@k and mrr look for a chunk that answers the question by itself. recall@5
    is the share of all marked passages the first five chunks hold between them.
    ndcg@5 compares the order of the list with the best possible one.
    """
    top = ranked[:TOP]
    grades = [grade(chunk, marks) for chunk in top]
    rank = first_answer(grades)
    best = _dcg(sorted(book_grades, reverse=True)[:TOP])
    return {
        "hit@1": float(rank == 1),
        "hit@3": float(rank is not None and rank <= 3),
        "hit@5": float(rank is not None),
        "mrr": 1 / rank if rank else 0.0,
        "recall@5": sum(share_held(p, top) >= MIN_SHARE for p, _ in marks) / len(marks),
        "ndcg@5": _dcg(grades) / best if best else 0.0,
    }
