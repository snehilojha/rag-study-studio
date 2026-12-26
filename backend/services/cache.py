"""Caching helpers.

Generated study content is cached per topic, and every entry is tagged with the
book it was built from. SQLite reuses IDs after a delete, so a new book can get
the same topic IDs as a deleted one; clearing the deleted book's entries keeps
the new book from being served the old book's content.
"""

import logging

from diskcache import Cache
from config import settings

logger = logging.getLogger(__name__)

cache = Cache(settings.CACHE_DIR)


def _book_tag(book_id: int) -> str:
    return f"book_{book_id}"

def get_cache(key):
    """Get a cached value."""
    return cache.get(key)

def set_cache(key, value, *, book_id: int):
    """Set a cached value, tagged with the book it was built from."""
    cache.set(key, value, expire=settings.CACHE_EXPIRATION, tag=_book_tag(book_id))


def clear_book_cache(book_id: int) -> int:
    """Remove everything cached for one book. Returns how many entries were removed."""
    removed = cache.evict(_book_tag(book_id))
    logger.info("Cleared %d cached entries for book_id=%d.", removed, book_id)
    return removed


def clear_all_cache() -> int:
    """Remove every cached entry. Returns how many were removed."""
    removed = cache.clear()
    logger.info("Cleared all %d cached entries.", removed)
    return removed


