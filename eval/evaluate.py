#!/usr/bin/env python
"""Retrieval evaluation for this stack.

Scores Qdrant retrieval against a question set. Two variants are measured on
every run:

    retrieval   search_chunks(top_k=N) -> first K   -- what the vector store finds
    reranked    the same N chunks -> rerank(K)      -- what the app actually shows

The delta between them is what the cross-encoder buys. The old FAISS harness
had no reranker and could not measure this.

How a chunk is judged depends on the question set:

    questions_v2.json   by the passages marked for each question: does the chunk
                        hold one that answers it? See passages.py
    questions.json      by keywords: are at least MATCH_THRESHOLD of the
                        question's keyword roots in the chunk? Only for comparing
                        with results saved before the passages were marked

The app rewrites each question with the LLM before searching. By default the
eval searches with the question as written; --rewrite runs the app's rewrite
step first, so the two can be compared. Rewrites are saved in rewrites.json and
reused, because the LLM can word the same question differently each time.

Every result file records the config that produced it. Runs are only comparable
when that config matches; --compare enforces this rather than trusting you to
remember.

Usage:
    python eval/evaluate.py
    python eval/evaluate.py --debug
    python eval/evaluate.py --search dense
    python eval/evaluate.py --rewrite
    python eval/evaluate.py --book-id 1
    python eval/evaluate.py --output eval/results/baseline.json
    python eval/evaluate.py --compare eval/results/baseline.json
    python eval/evaluate.py --questions eval/questions.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

import passages

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
# Rewrites made by --rewrite, kept so reruns are free and search the same text.
REWRITES_PATH = REPO_ROOT / "eval" / "rewrites.json"

# Keyword scoring -- carried over from the archived harness.
# 0.67 == at least 2 of 3 keywords. Strict AND-matching was too brittle: one
# rare or inflected keyword produced false negatives on correct retrievals.
MATCH_THRESHOLD = 0.67
# 5 chars catches most useful roots without over-truncating short words:
# "generalizes" -> "gener", "branching" -> "branc", "bayes" -> "bayes".
MIN_ROOT_LEN = 5

KEYWORD_METRICS = ("hit@1", "hit@3", "hit@5", "mrr")
# Result files saved before the rename use these names.
OLD_NAMES = {"hit@1": "p1", "hit@3": "p3", "hit@5": "p5"}
VARIANTS = ("retrieval", "reranked")

# Scored apart, because an average would hide which kind got better or worse.
GROUPS = {
    "book": "Questions about the book",
    "follow_up": "Follow-ups, written out in full",
    "follow_up_typed": "Follow-ups, as typed",
}


# Keyword scoring -- no dependency on how the chunks were retrieved
def keyword_root(kw: str) -> str:
    """Truncate a keyword to a root for stem-aware substring matching."""
    return kw.lower()[:min(MIN_ROOT_LEN, len(kw))]


def chunk_matches(chunk: dict, keywords: list[str]) -> bool:
    """True when enough of the question's keyword roots appear in the chunk."""
    text = chunk.get("text", "").lower()
    required = max(1, round(len(keywords) * MATCH_THRESHOLD))
    matched = sum(1 for kw in keywords if keyword_root(kw) in text)
    return matched >= required


def reciprocal_rank(chunks: list[dict], keywords: list[str]) -> float:
    """1 / (1-based rank of the first relevant chunk), or 0.0 if none match."""
    for i, chunk in enumerate(chunks):
        if chunk_matches(chunk, keywords):
            return 1.0 / (i + 1)
    return 0.0


def keyword_score(chunks: list[dict], keywords: list[str]) -> dict:
    """Per-question scores for one ranked list, judged by keywords."""
    return {
        "hit@1": 1.0 if chunks and chunk_matches(chunks[0], keywords) else 0.0,
        "hit@3": 1.0 if any(chunk_matches(c, keywords) for c in chunks[:3]) else 0.0,
        "hit@5": 1.0 if any(chunk_matches(c, keywords) for c in chunks[:5]) else 0.0,
        "mrr": reciprocal_rank(chunks, keywords),
    }


# The question set -- what gets searched, and the marked passages it is judged by
def uses_passages(questions: list[dict]) -> bool:
    return any("passages" in q for q in questions)


def build_cases(questions: list[dict]) -> list[dict]:
    """One case per search: {group, search, question}.

    A follow-up is searched twice: written out in full, which is the best a chat
    history could do, and as typed, which is what the app searches for today.
    Questions the book can't answer are left out, because no search result is
    right or wrong for them.
    """
    cases = []
    for q in questions:
        kind = q.get("kind", "book")
        if kind == "book":
            cases.append({"group": "book", "search": q["question"], "question": q})
        elif kind == "follow_up":
            cases.append({"group": "follow_up", "search": q["full_question"], "question": q})
            cases.append({"group": "follow_up_typed", "search": q["question"], "question": q})
        elif kind != "not_in_book":
            raise ValueError(f"unknown kind of question: {kind!r}")
    return sorted(cases, key=lambda c: list(GROUPS).index(c["group"]))


class MarkedBook:
    """The book the passages are marked in, and where its chunks and passages are."""

    def __init__(self, book_id: int, text: passages.BookText, questions: list[dict]):
        self.book_id = book_id
        self._text = text
        self._marks = {
            q["question"]: [(text.find_passage(p), passages.GRADES[p["grade"]]) for p in q["passages"]]
            for q in questions if q.get("passages")
        }
        self._chunks: list[passages.Span] = []

    def load_chunks(self) -> None:
        """Place every chunk of the book, to know the best result each question could get."""
        from services.vector_store import COLLECTION_NAME, _get_client

        offset = None
        while True:
            points, offset = _get_client().scroll(COLLECTION_NAME, limit=256, offset=offset, with_payload=True)
            self._chunks += [self.place(p.payload) for p in points if p.payload["book_id"] == self.book_id]
            if offset is None:
                return

    def place(self, chunk: dict) -> passages.Span:
        if chunk["book_id"] != self.book_id:
            return passages.NOWHERE
        return self._text.find_chunk(chunk["text"], chunk["page_number"])

    def score(self, question: dict, chunks: list[dict]) -> tuple[dict, list[int]]:
        """The scores for one ranked list, and the grade of each chunk in it."""
        marks = self._marks[question["question"]]
        ranked = [self.place(c) for c in chunks]
        book_grades = [passages.grade(c, marks) for c in self._chunks]
        return passages.score(ranked, marks, book_grades), [passages.grade(c, marks) for c in ranked]

    def without_an_answer(self, cases: list[dict]) -> list[str]:
        """Questions no chunk can answer, because every passage that would is cut too short."""
        return [
            question for question in dict.fromkeys(c["question"]["question"] for c in cases)
            if passages.ANSWERS not in (passages.grade(c, self._marks[question]) for c in self._chunks)
        ]


def find_marked_book(questions: list[dict], book_id: int | None) -> MarkedBook:
    """The ready book that holds every marked passage. Raises LookupError if none does."""
    from sqlmodel import Session, select
    from database import engine
    from models import Book, BookStatus
    from services.pdf_extractor import extract_pages

    with Session(engine) as session:
        books = [(b.id, b.title, b.file_path)
                 for b in session.exec(select(Book).where(Book.status == BookStatus.ready).order_by(Book.id))
                 if book_id is None or b.id == book_id]
    if not books:
        raise LookupError(f"no ready book has id {book_id}")
    problems = []
    for id_, title, path in books:
        try:
            book = MarkedBook(id_, passages.BookText(extract_pages(path, 1, 10**6)), questions)
        except LookupError as exc:
            problems.append(f"  [{id_}] {title[:50]}: {exc}")
            continue
        book.load_chunks()
        return book
    raise LookupError("no ready book holds every marked passage:\n" + "\n".join(problems))


# Retrieval -- the same candidates, in search order and in reranked order
def retrieve_variants(
    query: str,
    *,
    book_id: int | None,
    retrieve_k: int,
    use_reranker: bool,
    search: str,
    fusion: str,
) -> dict[str, list[dict]]:
    """Return {variant: all retrieve_k chunks, ranked} for one query.

    Both variants embed through services.embedder, so a change there (the
    asymmetric query prefix, for one) shows up in these numbers automatically.
    """
    from services.embedder import embed_query
    from services.vector_store import search_chunks
    from services.reranker import rerank

    candidates = search_chunks(query_vector=embed_query(query), query_text=query, book_id=book_id,
                               top_k=retrieve_k, mode=search, fusion=fusion)
    out: dict[str, list[dict]] = {"retrieval": candidates}
    if use_reranker:
        out["reranked"] = rerank(query, candidates, top_k=retrieve_k)
    return out


# Query rewrite -- the app's step before search, run on demand
def rewrite_setup() -> str:
    """Name the app's current rewrite step: provider, model, and a hash of its prompt and code.

    Saved rewrites are only reused under the same name, so changing the prompt,
    the model or _rewrite_query() (its temperature, say) makes fresh ones.
    """
    import inspect
    from config import settings
    from prompts.query_rewrite import QUERY_REWRITE_SYSTEM, query_rewrite_user
    from services.qa_service import _rewrite_query

    text = QUERY_REWRITE_SYSTEM + query_rewrite_user("{question}") + inspect.getsource(_rewrite_query)
    digest = hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()[:12]
    return f"{settings.LLM_PROVIDER}:{settings.LLM_MODEL}:{digest}"


def load_rewrites(texts: list[str], setup: str) -> dict[str, str]:
    """{text: rewritten query}, reusing saved rewrites for this setup and saving new ones.

    The LLM can word the same question differently on each call. Rewriting once
    and reusing it keeps reruns comparable: only the code being tested changes.
    """
    from services.qa_service import _rewrite_query

    saved = json.loads(REWRITES_PATH.read_text(encoding="utf-8")) if REWRITES_PATH.exists() else {}
    mine = saved.setdefault(setup, {})
    new = [text for text in dict.fromkeys(texts) if text not in mine]
    for text in new:
        mine[text] = _rewrite_query(text)
    if new:
        REWRITES_PATH.write_text(json.dumps(saved, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    rewrites = {text: mine[text] for text in texts}
    unchanged = sum(1 for q, r in rewrites.items() if r == q)
    print(f"Rewrites: {len(rewrites) - len(new)} reused, {len(new)} new"
          + (f", {unchanged} left as written (rewrite failed)" if unchanged else "")
          + f"  [{setup}]")
    return rewrites


# Provenance -- a result file nobody can misread later
def file_hash(path: str) -> str | None:
    p = Path(path)
    if not p.is_file():
        return None
    return hashlib.sha256(p.read_bytes()).hexdigest()[:12]

def collect_config(args, by_passages: bool) -> dict:
    """Snapshot everything that would invalidate a comparison."""
    from config import settings

    reranker = {"reranker_model": None}
    if args.rerank:
        from services.reranker import PIECE_TOKENS, RERANKER_MODEL, SEARCH_WEIGHT
        reranker = {"reranker_model": RERANKER_MODEL, "reranker_piece_tokens": PIECE_TOKENS,
                    "reranker_search_weight": SEARCH_WEIGHT}

    cfg = {
        "embedding_model": settings.EMBEDDING_MODEL,
        **reranker,
        "chunk_size": settings.CHUNK_SIZE,
        "chunk_overlap": settings.CHUNK_OVERLAP,
        "top_k": args.top_k,
        "retrieve_k": args.retrieve_k,
        "search_mode": args.search,
        "fusion": args.fusion,
        "rewrite": rewrite_setup() if args.rewrite else None,
        "book_id_filter": args.book_id,
        **({"scoring": "passages", "min_share": passages.MIN_SHARE} if by_passages else
           {"scoring": "keywords", "match_threshold": MATCH_THRESHOLD, "min_root_len": MIN_ROOT_LEN}),
    }
    from services.embedder import _load_model, get_query_prefix
    model = _load_model()
    cfg['query_prefix'] = get_query_prefix()
    cfg['device'] = model.device.type
    cfg['dtype'] = str(next(model.parameters()).dtype)
    cfg['versions'] = { 
        name: version(name)
        for name in ("torch", "sentence-transformers", "qdrant-client", "fastembed")
    }

    try:
        from services.vector_store import COLLECTION_NAME, KEYWORD_MODEL, PREFETCH_MULTIPLIER, _get_client
        cfg["keyword_model"] = KEYWORD_MODEL
        cfg['prefetch_per_leg'] = args.retrieve_k * PREFETCH_MULTIPLIER
        cfg["collection"] = COLLECTION_NAME
        cfg["points"] = _get_client().count(COLLECTION_NAME).count
    except Exception as exc:  # noqa: BLE001 -- provenance is best-effort
        cfg["collection_error"] = str(exc)

    try:
        from sqlmodel import Session, select
        from database import engine
        from models import Book
        with Session(engine) as session:
            cfg["corpus"] = [
                {"id": b.id, "title": b.title, "status": b.status.value, "sha256": file_hash(b.file_path)}
                for b in session.exec(select(Book).order_by(Book.id)).all()
            ]
    except Exception as exc:  # noqa: BLE001
        cfg["corpus_error"] = str(exc)

    return cfg


# Config keys that make two runs incomparable if they differ.
BLOCKING_KEYS = (
    "embedding_model", "chunk_size", "chunk_overlap",
    "top_k", "book_id_filter", "scoring", "min_share", "match_threshold", "min_root_len",
    "device", "reranker_model", "reranker_piece_tokens", "reranker_search_weight", "retrieve_k","prefetch_per_leg", "query_prefix",
    "search_mode", "keyword_model", "fusion", "rewrite",
)

# Settings older result files don't record, with the value those runs used.
UNRECORDED_DEFAULTS = {"fusion": "rrf", "rewrite": None, "scoring": "keywords"}


def groups_of(result: dict) -> dict:
    """{group: {variant: scores}}. Result files saved before groups existed only had book questions."""
    if "groups" in result:
        return {name: g["metrics"] for name, g in result["groups"].items()}
    return {"book": result["metrics"]}


def print_moves(prior: dict, current: dict) -> None:
    """Name the questions whose first full answer moved, so a change can be looked at, not just counted."""
    def ranks(result):
        return {(q["group"], q["question"]): q["first_answer"]
                for q in result["questions"] if "first_answer" in q}

    def shown(rank):
        return "not found" if rank is None else str(rank)

    before, now = ranks(prior), ranks(current)
    for variant in VARIANTS:
        moves = [(key, before[key][variant], now[key][variant]) for key in now
                 if key in before and variant in before[key] and variant in now[key]
                 and before[key][variant] != now[key][variant]]
        if not moves:
            continue
        better = [m for m in moves if (m[2] or 999) < (m[1] or 999)]
        print(f"\n  [{variant}] rank of the first full answer: "
              f"{len(better)} better, {len(moves) - len(better)} worse")
        for (group, question), was, is_now in sorted(moves, key=lambda m: m in better):
            mark = "+" if (is_now or 999) < (was or 999) else "-"
            print(f"    {mark} {shown(was):>9} -> {shown(is_now):<9} {question[:60]}"
                  + ("" if group == "book" else f"  ({GROUPS[group].lower()})"))


def compare(current: dict, prior_path: Path) -> None:
    """Print a delta table, refusing to imply comparability that isn't there."""
    with prior_path.open(encoding="utf-8") as f:
        prior = json.load(f)

    if "config" not in prior or not ("groups" in prior or "metrics" in prior):
        print(f"\n! {prior_path} is not a result file from this harness -- not comparing.")
        print("  Historical numbers in eval/results/ came from FAISS + all-mpnet-base-v2")
        print("  on a different corpus. They are not a baseline for this stack.")
        return

    drift = [
        (k, prior["config"].get(k, UNRECORDED_DEFAULTS.get(k)), current["config"].get(k))
        for k in BLOCKING_KEYS
        if prior["config"].get(k, UNRECORDED_DEFAULTS.get(k)) != current["config"].get(k)
    ]

    prior_books = {(b["id"], b.get("sha256")) for b in prior["config"].get("corpus", [])}
    current_books = {(b["id"], b.get("sha256")) for b in current["config"].get("corpus", [])}
    corpus_changed = prior_books != current_books

    def judged_by(result):
        return [(q["question"], q.get("keywords"), q.get("marks")) for q in result["questions"]]

    questions_changed = judged_by(prior) != judged_by(current)

    print(f"\n-- vs {prior_path.name} ({prior.get('run_at', 'unknown date')}) " + "-" * 12)

    if drift or corpus_changed or questions_changed:
        print("\n  ! CONFIG DRIFT -- these runs measure different systems.")
        for key, was, now in drift:
            print(f"    {key}: {was} -> {now}")
        if corpus_changed:
            print(f"    corpus: books {sorted(prior_books)} -> {sorted(current_books)}")
        if questions_changed:
            print("    questions: the question set changed")
        print("    The deltas below are not attributable to any single change.\n")

    prior_groups, current_groups = groups_of(prior), groups_of(current)
    for group in current_groups:
        if group not in prior_groups:
            continue
        print(f"\n  {GROUPS[group]}")
        print(f"  {'metric':<10}{'prior':<10}{'current':<10}{'delta':<10}")
        print("  " + "-" * 38)
        for variant in VARIANTS:
            old, new = prior_groups[group].get(variant), current_groups[group].get(variant)
            if old is None or new is None:
                continue
            print(f"  [{variant}]")
            for m, now in new.items():
                was = old.get(m, old.get(OLD_NAMES.get(m)))
                if was is None:
                    continue
                print(f"  {m:<10}{was:<10.3f}{now:<10.3f}{now - was:+.3f}")
    print_moves(prior, current)


# RUN
def short_hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def evaluate(cases: list[dict], args, book: MarkedBook | None, rewrites: dict[str, str] | None = None) -> dict:
    """Search every case and score it: by passages when `book` is given, by keywords when not."""
    rows = []
    for case in cases:
        question = case["question"]
        searched = rewrites[case["search"]] if rewrites else case["search"]
        results = retrieve_variants(
            searched,
            book_id=args.book_id,
            retrieve_k=args.retrieve_k,
            use_reranker=args.rerank,
            search=args.search,
            fusion=args.fusion,
        )

        row = {"group": case["group"], "question": question["question"], "scores": {}}
        if searched != question["question"]:
            row["searched_for"] = searched
        if book:
            row["marks"] = short_hash(question["passages"])
            row["first_answer"] = {}
        else:
            row["keywords"] = question["keywords"]
        for v, chunks in results.items():
            if book:
                row["scores"][v], grades = book.score(question, chunks)
                row["first_answer"][v] = passages.first_answer(grades)
            else:
                row["scores"][v] = keyword_score(chunks[:args.top_k], question["keywords"])
        rows.append(row)

        if args.debug:
            print_row(row, results, first=len(rows) == 1)

    groups = {}
    for name in GROUPS:
        mine = [r for r in rows if r["group"] == name]
        if mine:
            groups[name] = {"n": len(mine), "metrics": {
                v: {m: sum(r["scores"][v][m] for r in mine) / len(mine) for m in mine[0]["scores"][v]}
                for v in mine[0]["scores"]
            }}
            if book:
                groups[name]["found_in_search"] = sum(r["first_answer"]["retrieval"] is not None for r in mine)
    return {"groups": groups, "questions": rows}


def print_row(row: dict, results: dict[str, list[dict]], first: bool) -> None:
    """One --debug line per search, with what came first when the answer isn't in the top 5."""
    if first:
        label = "rank of the first full answer" if "first_answer" in row else "in the top 1 / top 5"
        print(f"\n{label}\n" + "".join(f"{v:<12}" for v in results) + "question\n" + "-" * 96)
    for v in results:
        if "first_answer" in row:
            print(f"{row['first_answer'][v] or '-':<12}", end="")
        else:
            hits = ("hit" if row["scores"][v][m] else "-" for m in ("hit@1", "hit@5"))
            print(f"{' / '.join(hits):<12}", end="")
    print(row["question"][:60] + ("" if row["group"] == "book" else f"  ({GROUPS[row['group']].lower()})"))
    if "searched_for" in row:
        print(f"      searched for: {row['searched_for'][:90]}")
    if not any(s["hit@5"] for s in row["scores"].values()):
        if "keywords" in row:
            print(f"      roots={[keyword_root(k) for k in row['keywords']]}")
        top = list(results.values())[-1]
        preview = " ".join(top[0]["text"][:110].split()) if top else "(nothing retrieved)"
        print(f"      came first (p.{top[0].get('page_number') if top else None}): {preview}...")


def print_metrics(result: dict, retrieve_k: int) -> None:
    for name, group in result["groups"].items():
        metrics = group["metrics"]
        print(f"\n-- {GROUPS[name]} ({group['n']}) " + "-" * max(0, 44 - len(GROUPS[name])))
        print(f"  {'':<10}" + "".join(f"{v:<12}" for v in metrics))
        for m in metrics["retrieval"]:
            print(f"  {m:<10}" + "".join(f"{metrics[v][m]:<12.3f}" for v in metrics))
        if "found_in_search" in group:
            print(f"  A full answer is among the {retrieve_k} chunks searched for "
                  f"{group['found_in_search']} of {group['n']}")

    metrics = result["groups"]["book"]["metrics"]
    if len(metrics) < 2:
        return
    if "first_answer" in result["questions"][0]:
        # Past the end of the list counts as one place lower than the last chunk.
        ranks = [[q["first_answer"][v] or retrieve_k + 1 for v in VARIANTS]
                 for q in result["questions"] if q["group"] == "book"]
        up, down = sum(b < a for a, b in ranks), sum(b > a for a, b in ranks)
        print(f"\n  On the book questions, the reranker moved the first full answer up for {up}, "
              f"down for {down}, and left {len(ranks) - up - down} where they were.")
    else:
        best = max(metrics["reranked"][m] - metrics["retrieval"][m] for m in metrics["retrieval"])
        verdict = "earns its place" if best > 0.02 else "is not measurably helping"
        print(f"\n  Reranker {verdict} on the book questions (best gain {best:+.3f}).")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate retrieval quality against Qdrant.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--questions", default=str(REPO_ROOT / "eval" / "questions_v2.json"),
                        help="Question set JSON (default: eval/questions_v2.json)")
    parser.add_argument("--book-id", type=int, default=None,
                        help="Restrict retrieval to one book (default: whole corpus)")
    parser.add_argument("--top-k", type=int, default=5,
                        help="Ranked list length that gets scored by keywords (default: 5). "
                             "Scoring by passages always uses 5, what the app shows")
    parser.add_argument("--retrieve-k", type=int, default=12,
                        help="Over-fetch depth before reranking; matches qa_service (default: 12)")
    parser.add_argument("--search", choices=("hybrid", "dense", "sparse"), default="hybrid",
                        help="hybrid = meaning + keywords (what the app uses), dense = meaning only, "
                             "sparse = keywords only (default: hybrid)")
    parser.add_argument("--fusion", choices=("dbsf", "rrf"), default="dbsf",
                        help="How hybrid search merges its two lists: dbsf = by scaled score "
                             "(what the app uses), rrf = by position (default: dbsf)")
    parser.add_argument("--rewrite", action="store_true",
                        help="Rewrite each question with the app's LLM rewrite step before searching, "
                             "as the app does. Rewrites are saved in eval/rewrites.json and reused")
    parser.add_argument("--no-rerank", dest="rerank", action="store_false",
                        help="Skip the reranked variant (faster; retrieval only)")
    parser.add_argument("--output", default=None, help="Write results JSON here")
    parser.add_argument("--compare", default=None,
                        help="Prior result file from this harness to diff against")
    parser.add_argument("--debug", action="store_true",
                        help="One line per question, with what came first when the answer was missed")
    args = parser.parse_args()
    if args.retrieve_k < args.top_k:
        parser.error("--retrieve-k can't be smaller than --top-k")

    # Book text has characters Windows can't write to a file or pipe by default.
    sys.stdout.reconfigure(encoding="utf-8")

    # Resolve user paths before the chdir below.
    questions_path = Path(args.questions).resolve()
    output_path = Path(args.output).resolve() if args.output else None
    compare_path = Path(args.compare).resolve() if args.compare else None

    if not questions_path.exists():
        print(f"error: no question set at {questions_path}", file=sys.stderr)
        return 2

    # backend/ uses absolute imports (`from config import settings`) and reads
    # its .env relative to the working directory, so run from there.
    sys.path.insert(0, str(BACKEND_DIR))
    os.chdir(BACKEND_DIR)

    with questions_path.open(encoding="utf-8") as f:
        questions = json.load(f)

    print(f"Questions: {len(questions)} from {questions_path.name}")
    print("Loading models and connecting to Qdrant...")

    by_passages = uses_passages(questions)
    config = collect_config(args, by_passages)
    corpus = config.get("corpus", [])
    ready = [b for b in corpus if b["status"] == "ready"]
    print(f"Corpus: {len(ready)} ready book(s), {config.get('points', '?')} points"
          + (f", filtered to book_id={args.book_id}" if args.book_id else ""))
    print(f"Search: {args.search}, merged with {args.fusion}"
          + (", questions rewritten first" if args.rewrite else ""))
    for b in ready:
        print(f"  [{b['id']}] {b['title'][:66]}")

    if not ready:
        print("\nerror: no books with status=ready -- ingest something first.", file=sys.stderr)
        return 1

    cases = build_cases(questions)
    book = None
    if by_passages:
        try:
            book = find_marked_book(questions, args.book_id)
        except LookupError as exc:
            print(f"\nerror: {exc}", file=sys.stderr)
            return 1
        unreachable = book.without_an_answer(cases)
        config["questions_no_chunk_can_answer"] = len(unreachable)
        for question in unreachable:
            print(f"  ! No chunk holds enough of any passage to answer: {question[:70]}")

    skipped = sum(q.get("kind") == "not_in_book" for q in questions)
    if skipped:
        print(f"Skipped {skipped} questions the book can't answer: they test the answer, not the search")

    rewrites = load_rewrites([c["search"] for c in cases], config["rewrite"]) if args.rewrite else None
    result = evaluate(cases, args, book, rewrites)
    result = {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "config": config,
        **result,
    }

    print_metrics(result, args.retrieve_k)

    if compare_path:
        compare(result, compare_path)

    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8") as f:
            json.dump(result, f, indent=2)
        print(f"\nWrote {output_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
