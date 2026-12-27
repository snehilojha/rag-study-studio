"""How the reranker orders chunks, checked with a stand-in for the model.

Run from the repo root:  python -m unittest discover tests
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from services import reranker  # noqa: E402


class FakeModel:
    """One token per word, and a score that is the share of a text's words found in the query."""

    def __init__(self):
        self.read = []

    def tokenizer(self, text, **_):
        spans, at = [], 0
        for word in text.split():
            start = text.index(word, at)
            at = start + len(word)
            spans.append((start, at))
        return {"offset_mapping": spans}

    def predict(self, pairs):
        self.read += [text for _, text in pairs]
        return [sum(w in query.split() for w in text.split()) / max(1, len(text.split())) for query, text in pairs]


def chunk(name, text, score):
    return {"id": name, "text": text, "score": score}


class Reranking(unittest.TestCase):
    def setUp(self):
        self.model = FakeModel()
        for target, value in (("_get_reranker", lambda: self.model), ("PIECE_TOKENS", 4)):
            patcher = patch.object(reranker, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def order(self, query, chunks, **kwargs):
        return [c["id"] for c in reranker.rerank(query, chunks, **kwargs)]

    def test_pieces_overlap_and_cover_the_whole_text(self):
        pieces = reranker._pieces("a b c d e f g", self.model.tokenizer)
        self.assertEqual(pieces, ["a b c d", "c d e f", "e f g"])
        self.assertEqual(reranker._pieces("a  b\nc d", self.model.tokenizer), ["a  b\nc d"])
        self.assertEqual(reranker._pieces("", self.model.tokenizer), [""])

    def test_an_answer_deep_in_a_long_chunk_counts_in_full(self):
        long = chunk("long", "x x x x x x x x x x cats sleep a lot", 1.0)
        short = chunk("short", "cats y y y", 1.0)
        ranked = reranker.rerank("cats sleep a lot", [short, long], top_k=2)
        self.assertEqual([c["id"] for c in ranked], ["long", "short"])
        self.assertEqual(ranked[0]["rerank_score"], 1.0)
        self.assertEqual(ranked[0]["text"], long["text"])  # the whole chunk comes back, not the piece

    def test_search_breaks_a_tie_between_equal_pieces(self):
        chunks = [chunk("low", "cats y y y", 0.2), chunk("high", "cats z z z", 0.9)]
        self.assertEqual(self.order("cats", chunks, top_k=2), ["high", "low"])

    def test_search_and_the_model_count_the_same_whatever_their_scales(self):
        texts = {"both": "cats sleep y y", "model": "cats sleep now y", "search": "y y y y"}
        for scale in (1, 1000):
            scores = {"both": 0.9 * scale, "model": 0.1 * scale, "search": 1.0 * scale}
            chunks = [chunk(n, texts[n], scores[n]) for n in texts]
            self.assertEqual(self.order("cats sleep now", chunks, top_k=3)[0], "both")

    def test_edges(self):
        self.assertEqual(reranker.rerank("cats", []), [])
        self.assertEqual(self.order("cats", [chunk("only", "cats", 0.5)], top_k=5), ["only"])
        self.assertEqual(self.order("dogs", [chunk("a", "x", 0.5), chunk("b", "y", 0.5)], top_k=1), ["a"])
        with patch.object(reranker.settings, "RAG_TOP_K", 1):
            self.assertEqual(len(reranker.rerank("cats", [chunk("a", "x", 1), chunk("b", "y", 0)])), 1)


if __name__ == "__main__":
    unittest.main()
