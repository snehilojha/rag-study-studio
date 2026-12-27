"""Places the dots of an idea map.

Left to right is the order of the book. Up and down only keeps things readable:
linked ideas pull together and close neighbours push apart. Positions are saved
with the map, as fractions of its width and height, so opening it is instant.
"""

from __future__ import annotations

import numpy as np

# The size the spacing below was tuned for, in pixels. The page can stretch it.
WIDTH_PER_CHAPTER = 47.0
MIN_WIDTH = 1180.0
HEIGHT = 540.0
TRIES = 12  # random starts; the one with the fewest touching dots is kept


def place(chapter_of: list[int], links: list[tuple[int, int]], chapters: int) -> list[tuple[float, float]]:
    """Return (x, y) for each idea, both between 0 and 1.

    Args:
        chapter_of: Each idea's chapter, counted from 0.
        links: (earlier idea, later idea) pairs, as positions in chapter_of.
        chapters: How many chapters the map has.
    """
    n = len(chapter_of)
    if n == 0:
        return []
    chapter = np.array(chapter_of)
    width = max(MIN_WIDTH, chapters * WIDTH_PER_CHAPTER)
    x = _across(chapter, links, chapters) * width
    y = _up_and_down(x, chapter, links)
    return [(round(float(a / width), 4), round(float(b), 4)) for a, b in zip(x, y)]


def _across(chapter: np.ndarray, links: list[tuple[int, int]], chapters: int) -> np.ndarray:
    """Chapter first, then how deep an idea sits inside its chapter."""
    n = len(chapter)
    depth = np.zeros(n)
    for _ in range(8):
        for a, b in links:
            if chapter[a] == chapter[b]:
                depth[b] = max(depth[b], min(depth[a] + 1, 4))
    x = np.zeros(n)
    for c in range(chapters):
        members = sorted(np.where(chapter == c)[0], key=lambda k: (depth[k], k))
        for rank, k in enumerate(members):
            x[k] = (c + 0.18 + 0.64 * rank / max(1, len(members) - 1)) / chapters
    return x


def _up_and_down(x: np.ndarray, chapter: np.ndarray, links: list[tuple[int, int]]) -> np.ndarray:
    n = len(x)
    if n == 1:
        return np.array([0.5])
    a, b = (np.array(links, dtype=int).reshape(-1, 2)).T
    used_later = np.bincount(a[chapter[a] != chapter[b]], minlength=n)
    radius = 3 + 1.75 * np.sqrt(used_later)

    dx = x[:, None] - x[None]
    near = np.exp(-(dx / 46) ** 2)
    np.fill_diagonal(near, 0)
    pull = 0.045 / np.sqrt(1 + np.abs(x[b] - x[a]) / 60)

    best = None
    for seed in range(TRIES):
        y = np.random.default_rng(seed).uniform(60, 540, n)
        for step in range(900):
            force = -(y - 300) * 0.010
            gap = (y[b] - y[a]) * pull
            np.add.at(force, a, gap)
            np.add.at(force, b, -gap)
            dy = y[:, None] - y[None]
            force += (near * np.sign(dy) * 416 / (np.abs(dy) + 14) ** 1.35).sum(1)
            y = np.clip(y + np.clip(force, -14, 14) * (1 - step / 950), 0, 600)
        distance = np.hypot(dx, y[:, None] - y[None]) + np.eye(n) * 999
        touching = (distance < radius[:, None] + radius[None] + 5).sum() / 2
        stretch = np.abs(y[b] - y[a]).mean() if len(a) else 0.0
        cost = touching * 60 + stretch - 0.5 * y.std()
        if best is None or cost < best[0]:
            best = (cost, y)

    # Use the whole height, then open a gap between dots that still touch. Dots that
    # come back in several chapters get extra room, because their names are shown.
    y = _stretch(best[1])
    y = (0.35 * y + 0.65 * np.argsort(np.argsort(y)) / (n - 1)) * HEIGHT
    big = (used_later > 1).astype(float)
    both_big = big[:, None] * big[None]
    room = radius[:, None] + radius[None] + 7 + 9 * both_big
    reach = 24 + 50 * both_big
    order = (np.arange(n)[:, None] - np.arange(n)[None]) * 1e-6
    for _ in range(400):
        dy = y[:, None] - y[None]
        close = (np.abs(dx) < reach) & (np.abs(dy) < room)
        push = np.where(close, (room - np.abs(dy)) * np.sign(dy + order), 0)
        np.fill_diagonal(push, 0)
        y = np.clip(y + push.sum(1) * 0.12, 0, HEIGHT)
    return _stretch(y)


def _stretch(y: np.ndarray) -> np.ndarray:
    """Rescale to fill 0 to 1."""
    span = y.max() - y.min()
    return (y - y.min()) / span if span else np.full(len(y), 0.5)
