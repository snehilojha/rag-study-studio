"""Find the text of one section of a PDF, from its heading to the next one.

A bookmark only gives a page, and several sections can share that page. So each
heading is looked up in the page's text, and a section ends at the next heading
of its own level or above, which keeps its sub-sections in it.
"""

from __future__ import annotations

import heapq
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import fitz  # PyMuPDF

from services.pdf_extractor import _valid_entries, join_split_words

# What a bookmark puts in front of a title: "8.1 ", "Chapter 8. ", "Part IV: ", "A. ".
LABEL = re.compile(r"^\s*(?:[^\W\d]+\s+)?(?:[\dIVXLC]+|[A-Z])(?:\.\d+)*[.:)]*\s+(?=\S)")
# The most letters a page may print in front of the title, such as "CHAPTER 8".
MAX_LABEL = 12
# A line printed in the same place and type on this share of pages is a page header or
# footer. Under half, because left and right pages can have different ones.
REPEATED = 1 / 3


@dataclass
class Line:
    start: int   # position in the document's text
    size: float  # largest type on the line
    plain: str   # letters and digits only, for comparing
    end: int
    place: tuple[int, str, float]  # height on the page, font and size


@dataclass
class Section:
    level: int
    title: str
    page: int    # as in the bookmark
    start: int   # position in the document's text


def section_text(file_path: str, title: str, page: int) -> str:
    """The text of the section with this bookmark, or "" if the PDF has no such bookmark."""
    text, sections, margins = _read(file_path, Path(file_path).stat().st_mtime_ns)
    for i, section in enumerate(sections):
        if section.title == title and section.page == page:
            end = next((s.start for s in sections[i + 1:] if s.level <= section.level), len(text))
            parts, at = [], section.start
            for start, stop in margins:
                if section.start <= start < end:
                    parts.append(text[at:start])
                    at = stop
            return join_split_words("".join([*parts, text[at:end]])).strip()
    return ""


@lru_cache(maxsize=4)
def _read(file_path: str, modified: int) -> tuple[str, list[Section], list[tuple[int, int]]]:
    """The document's text, its bookmarks' sections in reading order, and where its page headers and footers are.

    `modified` is only here so that a changed file is read again.
    """
    with fitz.open(file_path) as doc:
        text, page_starts, pages = _read_lines(doc)
        # Sorted, because some files list a bookmark away from where it points.
        bookmarks = sorted(_valid_entries(doc.get_toc(), doc.page_count), key=lambda b: b[2])

    letters = Counter()
    for line in (line for lines in pages for line in lines):
        letters[line.size] += len(line.plain)
    body = letters.most_common(1)[0][0] if letters else 0

    sections: list[Section] = []
    after = 0  # just past the previous heading
    for level, title, page in bookmarks:
        for number in (page, page + 1):  # some bookmarks land just before a page break
            heading = _find_heading(title, pages[number - 1], after, body) if number <= len(pages) else None
            if heading:
                start, after = heading[0].start, heading[1].start + 1
                break
        else:
            start = max(page_starts[page - 1], sections[-1].start if sections else 0)
        sections.append(Section(level, title, page, start))
    return text, sections, _margins(pages)


def _read_lines(doc) -> tuple[str, list[int], list[list[Line]]]:
    """The whole text, where each page starts in it, and each page's lines."""
    parts: list[str] = []
    page_starts: list[int] = []
    pages: list[list[Line]] = []
    at = 0
    for page in doc:
        page_starts.append(at)
        lines = []
        stored = [line for block in page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"] for line in block["lines"]]
        for i in _reading_order([line["bbox"] for line in stored]):
            spans = stored[i]["spans"]
            text = "".join(s["text"] for s in spans) + "\n"
            size = max((s["size"] for s in spans if s["text"].strip()), default=0)
            place = (round(stored[i]["bbox"][1]), spans[0]["font"] if spans else "", round(size, 1))
            lines.append(Line(at, round(size, 1), _plain(text), at + len(text), place))
            parts.append(text)
            at += len(text)
        pages.append(lines)
    return "".join(parts), page_starts, pages


def _margins(pages: list[list[Line]]) -> list[tuple[int, int]]:
    """Where the page headers and footers are in the text.

    They are the outermost lines of a page, in a place and type that many pages
    share. The document's main type is never taken for one, because full pages of
    text also start and end at the same height.
    """
    shared = Counter(place for lines in pages for place in {line.place for line in lines})
    main = Counter()
    for line in (line for lines in pages for line in lines):
        main[line.place[1:]] += len(line.plain)
    body = main.most_common(1)[0][0] if main else None

    found = set()
    for lines in pages:
        inward = sorted(lines, key=lambda line: line.place[0])
        for side in (inward, inward[::-1]):
            for line in side:
                if not line.size:
                    continue  # a blank line
                if line.place[1:] == body or shared[line.place] < REPEATED * len(pages):
                    break
                found.add((line.start, line.end))
    return sorted(found)


def _reading_order(boxes: list[tuple[float, float, float, float]]) -> list[int]:
    """The file's own order, except that no line comes before one printed above it.

    Some PDFs store a page's title after the text under it. Only lines that share
    some width are compared, so columns side by side stay in the file's order.
    """
    below: list[list[int]] = [[] for _ in boxes]
    waiting = [0] * len(boxes)
    for a, (ax0, ay0, ax1, ay1) in enumerate(boxes):
        for b, (bx0, by0, bx1, _) in enumerate(boxes):
            if (ay0 + ay1) / 2 < by0 and min(ax1, bx1) - max(ax0, bx0) > 1:
                below[a].append(b)
                waiting[b] += 1
    ready = [i for i, count in enumerate(waiting) if count == 0]
    order = []
    while ready:
        a = heapq.heappop(ready)
        order.append(a)
        for b in below[a]:
            waiting[b] -= 1
            if waiting[b] == 0:
                heapq.heappush(ready, b)
    return order


def _find_heading(title: str, lines: list[Line], after: int, body: float) -> tuple[Line, Line] | None:
    """The first and last line of this title, printed as a heading, from position `after` on.

    A title must fill whole lines, so a mention inside a sentence doesn't count.
    Page headers can repeat it, so the largest type wins.
    """
    found = []
    for name in dict.fromkeys((_plain(title), _plain(LABEL.sub("", title, count=1)))):  # with its number, then without
        best = opening = None
        for i, line in enumerate(lines):
            if not name or line.start < after or not line.plain:
                continue
            joined = ""
            for last in lines[i:]:
                joined += last.plain
                extra = len(joined) - len(name)
                if extra > MAX_LABEL:
                    break
                if extra >= 0 and joined.endswith(name):
                    if best is None or (line.size, -extra) > best[0]:
                        best = ((line.size, -extra), (line, last))
                    break
            if joined.startswith(name) and (opening is None or line.size > opening[0].size):
                opening = (line, line)  # the text goes on after the title: "Purpose. The purpose of ..."
        if best or opening:
            found.append(best[1] if best else opening)
    if len(found) == 2 and found[0][0].size <= body < found[1][0].size:
        return found[1]  # the title with its number was only a page header or footer
    return found[0] if found else None


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())
