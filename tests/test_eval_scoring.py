"""The eval's scoring, checked on a tiny book. No models, Qdrant or API keys.

Run from the repo root:  python -m unittest discover tests
"""

import io
import json
import math
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "eval"))

import evaluate  # noqa: E402
import passages  # noqa: E402
from passages import ANSWERS, HELPS, BookText, first_answer, grade, score, share_held  # noqa: E402

BOOK = BookText([
    (1, "Cats sleep a lot.\nDogs bark at night."),
    (2, "“Birds” sing at dawn, and they\n   stop"),
    (3, "at noon. Fish swim. Fish swim."),
])


def mark(page, first, last):
    return BOOK.find_passage({"page": page, "from": first, "to": last})


class FindingText(unittest.TestCase):
    def test_spacing_quotes_and_case_do_not_matter(self):
        self.assertEqual(mark(2, "birds sing", "at DAWN"), mark(2, "“Birds”  sing", "at dawn,"))

    def test_a_passage_can_run_onto_the_next_page(self):
        start, end = mark(2, "they stop", "at noon.")
        self.assertEqual(end - start, len("theystopatnoon"))

    def test_a_passage_must_start_on_its_page(self):
        with self.assertRaisesRegex(LookupError, "page 1 has no 'Birds sing'"):
            mark(1, "Birds sing", "at dawn")

    def test_a_start_found_twice_is_refused(self):
        with self.assertRaisesRegex(LookupError, "more than once"):
            mark(3, "Fish swim", "swim")

    def test_the_end_must_come_after_the_start(self):
        with self.assertRaisesRegex(LookupError, "no 'Cats sleep' after"):
            mark(1, "Dogs bark", "Cats sleep")

    def test_a_page_past_the_end_of_the_book(self):
        with self.assertRaises(LookupError):
            mark(99, "Cats sleep", "a lot")

    def test_empty_words_are_refused(self):
        with self.assertRaises(LookupError):
            mark(1, "...", "a lot")

    def test_a_chunk_is_found_from_its_page_on(self):
        self.assertEqual(BOOK.find_chunk("Dogs bark", 1), mark(1, "Dogs", "bark"))
        with self.assertRaises(LookupError):
            BOOK.find_chunk("Dogs bark", 2)


class Holding(unittest.TestCase):
    def test_share_of_a_passage(self):
        self.assertEqual(share_held((10, 20), [(0, 30)]), 1.0)
        self.assertEqual(share_held((10, 20), [(15, 30)]), 0.5)
        self.assertEqual(share_held((10, 20), [(20, 30)]), 0.0)

    def test_overlapping_chunks_are_not_counted_twice(self):
        self.assertEqual(share_held((0, 10), [(0, 6), (4, 8)]), 0.8)
        self.assertEqual(share_held((0, 10), [(4, 8), (0, 6), (0, 6)]), 0.8)

    def test_grade_needs_enough_of_one_passage(self):
        marks = [((0, 10), ANSWERS), ((20, 30), HELPS)]
        self.assertEqual(grade((0, 7), marks), ANSWERS)
        self.assertEqual(grade((0, 6), marks), 0)
        self.assertEqual(grade((5, 30), marks), HELPS)
        self.assertEqual(grade((0, 30), marks), ANSWERS)
        self.assertEqual(grade(passages.NOWHERE, marks), 0)


class Scores(unittest.TestCase):
    ANSWER, RELATED, OTHER = (0, 10), (20, 30), (50, 60)
    MARKS = [((0, 10), ANSWERS), ((20, 30), HELPS)]
    IN_BOOK = [ANSWERS, HELPS, 0, 0]

    def scores(self, *ranked):
        return score(list(ranked), self.MARKS, self.IN_BOOK)

    def test_the_best_order_scores_one_everywhere(self):
        self.assertEqual(set(self.scores(self.ANSWER, self.RELATED, self.OTHER).values()), {1.0})

    def test_the_answer_third(self):
        s = self.scores(self.OTHER, self.RELATED, self.ANSWER)
        self.assertEqual((s["hit@1"], s["hit@3"], s["hit@5"], s["mrr"]), (0.0, 1.0, 1.0, 1 / 3))
        self.assertEqual(s["recall@5"], 1.0)
        # Gains 1 at rank 2 and 3 at rank 3, against 3 at rank 1 and 1 at rank 2.
        self.assertAlmostEqual(s["ndcg@5"], (1 / math.log2(3) + 3 / 2) / (3 + 1 / math.log2(3)))

    def test_a_related_passage_is_not_an_answer(self):
        s = self.scores(self.RELATED)
        self.assertEqual((s["hit@5"], s["mrr"], s["recall@5"]), (0.0, 0.0, 0.5))
        self.assertGreater(s["ndcg@5"], 0)

    def test_only_the_first_five_count(self):
        s = self.scores(*[self.OTHER] * 5, self.ANSWER)
        self.assertEqual(set(s.values()), {0.0})
        self.assertEqual(first_answer([0] * 5 + [ANSWERS]), 6)

    def test_nothing_found(self):
        self.assertEqual(set(self.scores().values()), {0.0})

    def test_a_passage_split_between_two_found_chunks_counts_as_found(self):
        s = self.scores((0, 5), (5, 12))
        self.assertEqual((s["hit@5"], s["recall@5"]), (0.0, 0.5))


class QuestionSets(unittest.TestCase):
    def load(self, name):
        return json.loads((ROOT / "eval" / name).read_text(encoding="utf-8"))

    def test_every_question_in_the_set_is_well_formed(self):
        questions = self.load("questions_v2.json")
        self.assertEqual(len({q["id"] for q in questions}), len(questions))
        self.assertEqual(len({q["question"] for q in questions}), len(questions))
        for q in questions:
            with self.subTest(q["id"]):
                self.assertTrue(q["answer"])
                grades = [p["grade"] for p in q["passages"]]
                self.assertLessEqual(set(grades), set(passages.GRADES))
                self.assertEqual("answers" in grades, q["kind"] != "not_in_book")

    def test_follow_ups_are_searched_both_ways(self):
        cases = evaluate.build_cases(self.load("questions_v2.json"))
        count = {g: sum(c["group"] == g for c in cases) for g in evaluate.GROUPS}
        self.assertEqual(count, {"book": 48, "follow_up": 8, "follow_up_typed": 8})
        for c in cases:
            key = "full_question" if c["group"] == "follow_up" else "question"
            self.assertEqual(c["search"], c["question"][key])

    def test_the_old_questions_are_scored_by_keywords(self):
        old = self.load("questions.json")
        self.assertFalse(evaluate.uses_passages(old))
        self.assertEqual({c["group"] for c in evaluate.build_cases(old)}, {"book"})
        chunk = {"text": "Take a small step against the gradient."}
        self.assertEqual(evaluate.keyword_score([chunk], ["gradient", "minimize", "step"])["hit@1"], 1.0)
        self.assertEqual(evaluate.keyword_score([chunk], ["gradient", "minimize", "loss"])["hit@1"], 0.0)

    def test_an_unknown_kind_is_refused(self):
        with self.assertRaises(ValueError):
            evaluate.build_cases([{"kind": "typo", "question": "?"}])


class Comparing(unittest.TestCase):
    def result(self, ranks, marks="a", **config):
        rows = [{"group": "book", "question": q, "marks": marks, "first_answer": {"retrieval": r}}
                for q, r in ranks.items()]
        hit = sum(r == 1 for r in ranks.values()) / len(ranks)
        return {"config": {"scoring": "passages", "fusion": "dbsf", **config}, "questions": rows,
                "groups": {"book": {"n": len(rows), "metrics": {"retrieval": {"hit@1": hit}}}}}

    def compared(self, prior, current):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prior.json"
            path.write_text(json.dumps(prior), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                evaluate.compare(current, path)
        return out.getvalue()

    def test_moved_questions_are_named(self):
        text = self.compared(self.result({"up": 3, "down": 1, "lost": 2, "same": 1}),
                             self.result({"up": 1, "down": 2, "lost": None, "same": 1}))
        self.assertIn("1 better, 2 worse", text)
        self.assertRegex(text, r"\+ +3 -> 1 +up")
        self.assertRegex(text, r"- +1 -> 2 +down")
        self.assertRegex(text, r"- +2 -> not found +lost")
        self.assertNotIn("same", text)
        self.assertNotIn("DRIFT", text)

    def test_changed_marks_and_settings_are_drift(self):
        self.assertIn("the question set changed", self.compared(self.result({"q": 1}), self.result({"q": 1}, marks="b")))
        self.assertIn("min_share: 0.5 -> 0.7",
                      self.compared(self.result({"q": 1}, min_share=0.5), self.result({"q": 1}, min_share=0.7)))

    def test_results_saved_before_passages_can_still_be_read(self):
        old = {"config": {}, "metrics": {"retrieval": {"p1": 0.5}},
               "questions": [{"question": "q", "keywords": ["k"]}]}
        text = self.compared(old, self.result({"q": 1}, scoring="passages"))
        self.assertIn("scoring: keywords -> passages", text)
        self.assertRegex(text, r"hit@1 +0\.500 +1\.000 +\+0\.500")


if __name__ == "__main__":
    unittest.main()
