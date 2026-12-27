"""Idea map — how a book's ideas build on each other across its chapters.

One model reads the book once, chapter by chapter and in order. Each call gets
the ideas found so far plus the next chapter, and returns that chapter's new
ideas and which earlier ones it relies on. One last call shortens the names.

The read takes minutes and costs money, so it runs in the background and every
reply is saved as it arrives: a restart loses at most one chapter. The finished
map is saved with the book, so opening it calls no model.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import threading
import uuid

from sqlmodel import Session, select

from database import engine
from llm_providers.base import LLMClient
from models import Book, Chapter, IdeaMap, IdeaMapStatus
from prompts.idea_map import READ_SYSTEM, TIDY_SYSTEM, read_user, tidy_user
from services.idea_layout import place
from services.llm_client import get_map_client, parse_json
from services.pdf_extractor import SOURCE_FLAT, extract_pages, page_labels

logger = logging.getLogger(__name__)

# Parts of a book that teach nothing, by title.
SKIP_TITLES = re.compile(
    r"(front |inside |back )?cover|copyright|dedication|(brief |detailed )?(table of )?contents|"
    r"contributors?|about the (author|editor|reviewer)s?|acknowledge?ments?|foreword|preface|"
    r"epilogue|afterword|glossary|bibliography|references|index|colophon|packt page|"
    r"other books you may enjoy",
    re.IGNORECASE,
)
# Fewer pages or words than this is a divider ("Part II"), not a chapter.
MIN_CHAPTER_PAGES = 3
MIN_WORDS = 300
# More pages than this is a "Part" that holds the real chapters.
LONG_CHAPTER_PAGES = 100
# How a book with no usable outline is cut up.
MAX_PARTS = 30
MIN_PART_PAGES = 10

MAX_IDEAS = 12  # per chapter; the prompt asks for 7
TRIES = 3       # per chapter, when the reply isn't readable JSON

# "Chapter 8. Gradient Descent", "8 Gradient Descent", "A. Checklist"
NUMBERED = re.compile(r"(?:(?:chapter|appendix|part|unit|lesson|lecture)\s+)?(?:(\d{1,3})[.:]?|([A-Z]|[IVX]+)[.:])\s+(.+)", re.IGNORECASE)

# The AI is shown each idea as "Name (ch 3)" and sometimes copies the chapter too.
CHAPTER_TAG = re.compile(r"\s*\(ch [^()]*\)\s*$", re.IGNORECASE)

_start_lock = threading.Lock()


# ---------------------------------------------------------------------------
# What to read
# ---------------------------------------------------------------------------

def plan_sections(book: Book, chapters: list[Chapter]) -> list[dict]:
    """Choose the stretches of the book to read, in order.

    Normally these are its chapters. A chapter over LONG_CHAPTER_PAGES is really a
    "Part", so its topics are read instead. A book with no usable outline is cut
    into equal parts.
    """
    if book.structure_source == SOURCE_FLAT:
        last = max((c.end_page for c in chapters), default=0)
        size = max(MIN_PART_PAGES, -(-last // MAX_PARTS))
        spans = [(f"Pages {p} to {min(p + size - 1, last)}", p, min(p + size - 1, last)) for p in range(1, last + 1, size)]
    else:
        spans = []
        for chapter in sorted(chapters, key=lambda c: c.order_index):
            topics = sorted(chapter.topics, key=lambda t: t.order_index)
            is_part = chapter.end_page - chapter.start_page >= LONG_CHAPTER_PAGES and len(topics) > 1
            for item in topics if is_part else [chapter]:
                if item.end_page - item.start_page + 1 >= MIN_CHAPTER_PAGES:
                    spans.append((item.title.strip(), item.start_page, item.end_page))

    sections = []
    for title, start, end in spans:
        plain = re.sub(r"\s*\(.*?\)", "", title).strip()
        if SKIP_TITLES.fullmatch(plain):
            continue
        words = sum(len(text.split()) for _, text in extract_pages(book.file_path, start, end))
        if words >= MIN_WORDS:
            sections.append({"label": "", "title": title, "start_page": start, "end_page": end})

    # Use the book's own chapter numbers when every section has one, else count.
    parsed = [NUMBERED.fullmatch(s["title"]) for s in sections]
    own = [(m.group(1) or m.group(2)).upper() if m else "" for m in parsed]
    use_own = all(own) and len(set(own)) == len(own)
    for i, (section, match) in enumerate(zip(sections, parsed)):
        section["label"] = own[i] if use_own else str(i + 1)
        if match:
            section["title"] = match.group(3).strip()
    return sections


# ---------------------------------------------------------------------------
# Reading, in the background
# ---------------------------------------------------------------------------

def start(book: Book, session: Session) -> IdeaMap:
    """Start reading a book, or carry on from the last saved chapter.

    Does nothing if the map is ready or already being read. Raises ValueError when
    it can't start: no API key, or no text in the PDF.
    """
    get_map_client()  # a missing key should fail here, not in the background
    with _start_lock:
        row = session.get(IdeaMap, book.id, populate_existing=True)
        if row and row.status in (IdeaMapStatus.reading, IdeaMapStatus.ready):
            return row
        if not row:
            chapters = session.exec(select(Chapter).where(Chapter.book_id == book.id)).all()
            sections = plan_sections(book, chapters)
            if not sections:
                raise ValueError("There isn't enough text in this PDF to build a map.")
            row = IdeaMap(book_id=book.id, sections=sections)
        row.status = IdeaMapStatus.reading
        row.error = None
        row.run = uuid.uuid4().hex
        session.add(row)
        session.commit()
        session.refresh(row)
        # A daemon thread, so stopping the server doesn't wait minutes for the book.
        threading.Thread(target=_read_book, args=(book.id, row.run), daemon=True, name=f"idea-map-{book.id}").start()
    return row


def mark_interrupted(session: Session) -> None:
    """At startup, nothing is being read yet: a map that says so was cut off."""
    for row in session.exec(select(IdeaMap).where(IdeaMap.status == IdeaMapStatus.reading)).all():
        row.status = IdeaMapStatus.stopped
        row.error = "The backend restarted."
        session.add(row)
    session.commit()


def _save(book_id: int, run: str, **changes) -> bool:
    """Save progress. False if the book was deleted or another read took over."""
    with Session(engine) as session:
        row = session.get(IdeaMap, book_id)
        if not row or row.run != run:
            return False
        for field, value in changes.items():
            setattr(row, field, value)
        session.add(row)
        session.commit()
        return True


def _read_book(book_id: int, run: str) -> None:
    try:
        with Session(engine) as session:
            row, book = session.get(IdeaMap, book_id), session.get(Book, book_id)
            if not row or not book or row.run != run:
                return
            file_path, sections, replies, tidy = book.file_path, row.sections, list(row.replies), row.tidy
            topics = [{"id": t.id, "title": t.title, "start_page": t.start_page} for c in book.chapters for t in c.topics]

        llm = get_map_client()
        for number, section in enumerate(sections[len(replies):], start=len(replies) + 1):
            pages = extract_pages(file_path, section["start_page"], section["end_page"])
            ideas = collect_ideas(sections, replies)
            text = "\n".join(text for _, text in pages)
            replies = [*replies, _ask(llm, READ_SYSTEM, read_user(ideas, section["label"], text))]
            if not _save(book_id, run, replies=replies):
                logger.info("Idea map for book_id=%d: the book is gone, stopping.", book_id)
                return
            logger.info(
                "Idea map for book_id=%d: read %d of %d, %d ideas so far.",
                book_id, number, len(sections), len(collect_ideas(sections, replies)),
            )

        ideas = collect_ideas(sections, replies)
        if not ideas:
            raise RuntimeError("The AI found no ideas in this book.")
        if tidy is None:
            try:
                tidy = _ask(llm, TIDY_SYSTEM, tidy_user(ideas))
            except Exception:  # the map works without it, only with longer names
                logger.warning("Idea map for book_id=%d: couldn't tidy the names.", book_id, exc_info=True)

        result = build_map(file_path, sections, topics, replies, tidy or {})
        _save(book_id, run, tidy=tidy, result=result, status=IdeaMapStatus.ready)
        logger.info("Idea map for book_id=%d ready: %d ideas, %d links.", book_id, len(result["ideas"]), len(result["links"]))
    except Exception as exc:
        logger.exception("Idea map for book_id=%d stopped", book_id)
        _save(book_id, run, status=IdeaMapStatus.stopped, error=str(exc)[:300])


def _ask(llm: LLMClient, system: str, user: str) -> dict:
    """One call that must return a JSON object. Asks again if it doesn't."""
    for attempt in range(1, TRIES + 1):
        raw = llm.generate(system=system, user=user)
        try:
            reply = parse_json(raw)
            if isinstance(reply, dict):
                return reply
        except json.JSONDecodeError:
            pass
        logger.warning("Idea map: reply %d of %d wasn't a JSON object.", attempt, TRIES)
    raise RuntimeError(f"The AI's reply wasn't readable {TRIES} times in a row.")


# ---------------------------------------------------------------------------
# From the replies to a map
# ---------------------------------------------------------------------------

def _flat(text: str) -> str:
    """Letters and digits only, so line breaks and quote marks can't hide a match."""
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _items(reply: dict, key: str) -> list[dict]:
    """A list of objects from a reply, whatever the model really sent."""
    value = reply.get(key)
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _strings(value) -> list[str]:
    return [str(v).strip() for v in value if str(v).strip()] if isinstance(value, list) else []


def _find(ideas: list[dict], name) -> int | None:
    """The position of the idea with this name, or with this as another name."""
    name = str(name or "")
    for wanted in dict.fromkeys((_flat(name), _flat(CHAPTER_TAG.sub("", name)))):
        if not wanted:
            continue
        for exact in (True, False):
            for i, idea in enumerate(ideas):
                if wanted == _flat(idea["name"]) if exact else wanted in map(_flat, idea["also"]):
                    return i
    return None


def collect_ideas(sections: list[dict], replies: list[dict]) -> list[dict]:
    """Every idea found so far, in book order. A repeated idea keeps its first chapter."""
    ideas: list[dict] = []
    for chapter, reply in enumerate(replies):
        for item in _items(reply, "ideas")[:MAX_IDEAS]:
            name = str(item.get("name") or "").strip()
            if name and _find(ideas, name) is None:
                ideas.append({
                    "name": name,
                    "also": _strings(item.get("also"))[:3],
                    "what": str(item.get("what") or "").strip(),
                    "chapter": chapter,
                    "label": sections[chapter]["label"],
                })
    return ideas


# A place in the book: the page, then how far down it. Places compare in reading order.
Spot = tuple[int, int]


def find_quote(pages: dict[int, str], quote: str) -> Spot | None:
    """Where a quote is. `pages` maps page number to its _flat() text."""
    wanted = _flat(quote)
    if len(wanted) < 15:
        return None
    for number, text in pages.items():
        if wanted in text:
            return number, text.find(wanted)
    # Copied with a small slip, or running over a page break: take the page with
    # the longest unbroken piece, if that is most of the quote.
    best, size = None, 0
    for number, text in pages.items():
        match = difflib.SequenceMatcher(None, text, wanted, autojunk=False).find_longest_match()
        if match.size > size:
            best, size = (number, match.a), match.size
    return best if size >= max(18, 0.5 * len(wanted)) else None


def _first_mention(pages: dict[int, str], names: list[str]) -> Spot | None:
    """Where the first of these names that the pages use is. Plurals and "(PCA)" don't matter."""
    for name in names:
        wanted = _flat(re.sub(r"\(.*?\)", "", name)).removesuffix("s")
        if len(wanted) > 2:
            for number, text in pages.items():
                if wanted in text:
                    return number, text.find(wanted)
    return None


def _headings(pages: dict[int, str], topics: list[dict]) -> list[tuple[Spot, str, int]]:
    """The lessons that start on these pages, in order: (where, title, id)."""
    return sorted(
        ((t["start_page"], max(0, pages[t["start_page"]].find(_flat(t["title"])))), _flat(t["title"]), t["id"])
        for t in topics if t["start_page"] in pages
    )


def _lesson_at(spot: Spot, headings: list[tuple[Spot, str, int]]) -> int | None:
    """The lesson that covers a place: the last one whose heading comes before it."""
    before = [topic_id for start, _, topic_id in headings if start <= spot]
    return before[-1] if before else headings[0][2] if headings else None


def build_map(file_path: str, sections: list[dict], topics: list[dict], replies: list[dict], tidy: dict) -> dict:
    """Turn the saved replies into the map the page draws. Calls no model.

    topics: the book's lessons, as {"id", "title", "start_page"}.
    """
    ideas = collect_ideas(sections, replies)
    pages = [
        {number: _flat(text) for number, text in extract_pages(file_path, s["start_page"], s["end_page"])}
        for s in sections
    ]
    labels = page_labels(file_path, sections[0]["start_page"], sections[-1]["end_page"])
    broad = {i for i in (_find(ideas, name) for name in _strings(tidy.get("broad"))) if i is not None}

    # Where each idea is first explained: where its own chapter first names it, or an
    # earlier place that a quote about it comes from.
    taught = [_first_mention(pages[i["chapter"]], [i["name"], *i["also"]]) for i in ideas]
    for item in _items(tidy, "names"):  # the book may only use the everyday name
        i = _find(ideas, item.get("name"))
        if i is not None and taught[i] is None:
            taught[i] = _first_mention(pages[ideas[i]["chapter"]], [str(item.get("short") or ""), *_strings(item.get("also"))])

    links: dict[tuple[int, int], dict] = {}
    dropped = {"unknown idea": 0, "wrong order": 0, "quote not in book": 0, "too broad": 0}
    for chapter, reply in enumerate(replies):
        for use in _items(reply, "uses"):
            a, b = _find(ideas, use.get("needs")), _find(ideas, use.get("idea"))
            if a is None or b is None:
                dropped["unknown idea"] += 1
                continue
            if a == b or (a, b) in links or (b, a) in links:
                continue
            if ideas[a]["chapter"] > ideas[b]["chapter"]:
                dropped["wrong order"] += 1
                continue
            quote = re.sub(r"\s+", " ", str(use.get("quote") or "")).strip()
            spot = find_quote(pages[chapter], quote)
            if spot is None:
                dropped["quote not in book"] += 1
                continue
            for i in (a, b):
                if ideas[i]["chapter"] == chapter:
                    taught[i] = min(taught[i] or spot, spot)
            if a in broad:
                dropped["too broad"] += 1
                continue
            links[a, b] = {"how": str(use.get("how") or "").strip().rstrip("."), "quote": quote, "page": spot[0]}
    logger.info("Idea map: kept %d links, dropped %s.", len(links), dropped)

    # Pairs the book never states, from the tidy-up. The page shows them apart.
    unstated: dict[tuple[int, int], str] = {}
    for pair in _items(tidy, "related"):
        a, b = _find(ideas, pair.get("first")), _find(ideas, pair.get("later"))
        if a is None or b is None or ideas[a]["chapter"] >= ideas[b]["chapter"] or (a, b) in links:
            continue
        unstated[a, b] = str(pair.get("why") or "").strip().rstrip(".")

    headings = [_headings(p, topics) for p in pages]
    for i, idea in enumerate(ideas):
        names = {_flat(name) for name in [idea["name"], *idea["also"]]}
        own = next((start for start, title, _ in headings[idea["chapter"]] if title in names), None)
        # A heading with the idea's own name beats a mention before it.
        taught[i] = own or taught[i] or (sections[idea["chapter"]]["start_page"], 0)

    _rename(ideas, tidy)
    dots = place([i["chapter"] for i in ideas], list(links), len(sections))

    return {
        "chapters": sections,
        "ideas": [
            {
                "name": idea["name"],
                "also": idea["also"],
                "what": idea["what"],
                "chapter": idea["chapter"],
                "page_label": labels.get(spot[0], str(spot[0])),
                "topic_id": _lesson_at(spot, headings[idea["chapter"]]),
                "x": x,
                "y": y,
            }
            for idea, spot, (x, y) in zip(ideas, taught, dots)
        ],
        "links": [
            {"source": a, "target": b, "stated": True, "how": link["how"], "quote": link["quote"],
             "page_label": labels.get(link["page"], str(link["page"]))}
            for (a, b), link in links.items()
        ] + [
            {"source": a, "target": b, "stated": False, "how": why, "quote": "", "page_label": ""}
            for (a, b), why in unstated.items()
        ],
    }


def _rename(ideas: list[dict], tidy: dict) -> None:
    """Swap in the short names. The old name stays searchable, and names stay unique."""
    changes = [(_find(ideas, n.get("name")), str(n.get("short") or "").strip(), _strings(n.get("also"))) for n in _items(tidy, "names")]
    for i, short, also in changes:
        if i is None:
            continue
        old = ideas[i]["name"]
        taken = {_flat(idea["name"]) for k, idea in enumerate(ideas) if k != i}
        if short and _flat(short) not in taken:
            ideas[i]["name"] = short
        ideas[i]["also"] = list(dict.fromkeys(n for n in [old, *ideas[i]["also"], *also] if n != ideas[i]["name"]))
