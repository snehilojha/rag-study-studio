"""Idea map router — start a book's map, follow its progress, open it."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session

from database import get_session
from models import Book, IdeaMap
from services.idea_map import collect_ideas, start

router = APIRouter(prefix="/map", tags=["map"])


def _book_or_404(book_id: int, session: Session) -> Book:
    book = session.get(Book, book_id)
    if not book:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Book not found")
    return book


def _state(row: IdeaMap | None) -> dict:
    """What the page needs: how far the read is, and the map once it's ready."""
    if not row:
        return {"status": "none", "done": 0, "total": 0, "reading": None, "ideas_found": 0, "error": None, "map": None}
    done, total = len(row.replies), len(row.sections)
    return {
        "status": row.status.value,
        "done": done,
        "total": total,
        "reading": row.sections[done]["title"] if done < total else None,
        "ideas_found": len(row.result["ideas"] if row.result else collect_ideas(row.sections, row.replies)),
        "error": row.error,
        "map": row.result,
    }


# GET /map/{book_id} — progress, and the map once it's ready

@router.get("/{book_id}")
def get_idea_map(book_id: int, session: Session = Depends(get_session)) -> dict:
    """Return a book's idea map, or how far the read is. Never calls a model."""
    _book_or_404(book_id, session)
    return _state(session.get(IdeaMap, book_id))


# POST /map/{book_id} — start reading, or carry on

@router.post("/{book_id}", status_code=status.HTTP_202_ACCEPTED)
def build_idea_map(book_id: int, session: Session = Depends(get_session)) -> dict:
    """Start the background read, or carry on after the last saved chapter.

    This is the only route that costs money for the map. Calling it again while a
    read is running, or when the map is ready, changes nothing.
    """
    book = _book_or_404(book_id, session)
    try:
        return _state(start(book, session))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
