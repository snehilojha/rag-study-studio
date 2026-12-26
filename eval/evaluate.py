#!/usr/bin/env python
"""Retrieval evaluation for this stack.

Scores Qdrant retrieval against the hand-annotated question set in
questions.json, using hit@K and Mean Reciprocal Rank.

Two variants are measured on every run:

    retrieval   search_chunks(top_k=N) -> first K   -- what the vector store finds
    reranked    the same N chunks -> rerank(K)      -- what the app actually shows

The delta between them is what the cross-encoder buys. The old FAISS harness
had no reranker and could not measure this.

The app rewrites each question with the LLM before searching. By default the
eval searches with the question as written; --rewrite runs the app's rewrite
step first, so the two can be compared. Rewrites are saved in rewrites.json and
reused, because the LLM can word the same question differently each time.

Relevance is keyword presence, not human grading -- cheap enough to run on every
change, which is the whole point. A chunk counts as relevant when at least
MATCH_THRESHOLD of the question's keyword roots appear in its text.

The metric definitions, the 0.67 threshold, and the 5-character root truncation
are carried over from evaluate_faiss.py (rag_assistant, archived
2026-08-23). Nothing else from that file transfers -- see eval/README.md.

Every result file records the config that produced it. Runs are only comparable
when that config matches; --compare enforces this rather than trusting you to
remember.

Usage:
    python eval/evaluate.py --questions eval/questions.json
    python eval/evaluate.py --questions eval/questions.json --debug
    python eval/evaluate.py --questions eval/questions.json --search dense
    python eval/evaluate.py --questions eval/questions.json --rewrite
    python eval/evaluate.py --questions eval/questions.json --book-id 1
    python eval/evaluate.py --questions eval/questions.json --output eval/results/baseline.json
    python eval/evaluate.py --questions eval/questions.json --compare eval/results/baseline.json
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

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
# Rewrites made by --rewrite, kept so reruns are free and search the same text.
REWRITES_PATH = REPO_ROOT / "eval" / "rewrites.json"

# Relevance thresholds -- carried over from the archived harness.
# 0.67 == at least 2 of 3 keywords. Strict AND-matching was too brittle: one
# rare or inflected keyword produced false negatives on correct retrievals.
MATCH_THRESHOLD = 0.67
# 5 chars catches most useful roots without over-truncating short words:
# "generalizes" -> "gener", "branching" -> "branc", "bayes" -> "bayes".
MIN_ROOT_LEN = 5

METRICS = ("hit@1", "hit@3", "hit@5", "mrr")
# Result files saved before the rename use these names.
OLD_NAMES = {"hit@1": "p1", "hit@3": "p3", "hit@5": "p5"}
VARIANTS = ("retrieval", "reranked")


# Relevance scoring -- no dependency on how the chunks were retrieved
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


def score(chunks: list[dict], keywords: list[str]) -> dict:
    """Per-question scores for one ranked list."""
    return {
        "hit@1": 1.0 if chunks and chunk_matches(chunks[0], keywords) else 0.0,
        "hit@3": 1.0 if any(chunk_matches(c, keywords) for c in chunks[:3]) else 0.0,
        "hit@5": 1.0 if any(chunk_matches(c, keywords) for c in chunks[:5]) else 0.0,
        "mrr": reciprocal_rank(chunks, keywords),
    }


# Retrieval, collects both the 5 of both the retriever and reranker
def retrieve_variants(
    query: str,
    *,
    book_id: int | None,
    top_k: int,
    retrieve_k: int,
    use_reranker: bool,
    search: str,
    fusion: str,
) -> dict[str, list[dict]]:
    """Return {variant: ranked chunk dicts} for one query.

    Both variants embed through services.embedder, so a change there (the
    asymmetric query prefix, for one) shows up in these numbers automatically.
    """
    from services.embedder import embed_query
    from services.vector_store import search_chunks
    from services.reranker import rerank

    vector = embed_query(query)

    candidates = search_chunks(query_vector=vector, query_text=query, book_id=book_id,
                               top_k=retrieve_k, mode=search, fusion=fusion)
    out: dict[str, list[dict]] = {
        "retrieval": candidates[:top_k]
    }
    if not use_reranker:
        return out
    out['reranked'] = rerank(query, candidates, top_k = top_k)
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


def load_rewrites(questions: list[dict], setup: str) -> dict[str, str]:
    """{question: rewritten query}, reusing saved rewrites for this setup and saving new ones.

    The LLM can word the same question differently on each call. Rewriting once
    and reusing it keeps reruns comparable: only the code being tested changes.
    """
    from services.qa_service import _rewrite_query

    saved = json.loads(REWRITES_PATH.read_text(encoding="utf-8")) if REWRITES_PATH.exists() else {}
    mine = saved.setdefault(setup, {})
    new = [item["question"] for item in questions if item["question"] not in mine]
    for question in new:
        mine[question] = _rewrite_query(question)
    if new:
        REWRITES_PATH.write_text(json.dumps(saved, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    rewrites = {item["question"]: mine[item["question"]] for item in questions}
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

def collect_config(args) -> dict:
    """Snapshot everything that would invalidate a comparison."""
    from config import settings

    reranker_model = None
    if args.rerank:
        from services.reranker import RERANKER_MODEL
        reranker_model = RERANKER_MODEL

    cfg = {
        "embedding_model": settings.EMBEDDING_MODEL,
        "reranker_model": reranker_model,
        "chunk_size": settings.CHUNK_SIZE,
        "chunk_overlap": settings.CHUNK_OVERLAP,
        "top_k": args.top_k,
        "retrieve_k": args.retrieve_k,
        "search_mode": args.search,
        "fusion": args.fusion,
        "rewrite": rewrite_setup() if args.rewrite else None,
        "book_id_filter": args.book_id,
        "match_threshold": MATCH_THRESHOLD,
        "min_root_len": MIN_ROOT_LEN,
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
    "top_k", "book_id_filter", "match_threshold", "min_root_len",
    "device", "reranker_model", "retrieve_k","prefetch_per_leg", "query_prefix",
    "search_mode", "keyword_model", "fusion", "rewrite",
)

# Settings older result files don't record, with the value those runs used.
UNRECORDED_DEFAULTS = {"fusion": "rrf", "rewrite": None}


def compare(current: dict, prior_path: Path) -> None:
    """Print a delta table, refusing to imply comparability that isn't there."""
    with prior_path.open(encoding="utf-8") as f:
        prior = json.load(f)

    if "metrics" not in prior or "config" not in prior:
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

    prior_questions = [(q["question"], q["keywords"]) for q in prior["questions"]]
    current_questions = [(q["question"], q["keywords"]) for q in current["questions"]]
    questions_changed = prior_questions != current_questions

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

    print(f"  {'metric':<8}{'prior':<10}{'current':<10}{'delta':<10}")
    print("  " + "-" * 36)
    for variant in VARIANTS:
        if variant not in prior["metrics"] or variant not in current["metrics"]:
            continue
        print(f"  [{variant}]")
        for m in METRICS:
            old = prior["metrics"][variant]
            was = old.get(m, old.get(OLD_NAMES.get(m)))
            now = current["metrics"][variant].get(m)
            if was is None or now is None:
                continue
            delta = now - was
            sign = "+" if delta >= 0 else ""
            print(f"  {m:<8}{was:<10.3f}{now:<10.3f}{sign}{delta:.3f}")


# RUN
def evaluate(questions: list[dict], args, rewrites: dict[str, str] | None = None) -> dict:
    variants = list(VARIANTS) if args.rerank else ["retrieval"]
    totals = {v: {m: [] for m in METRICS} for v in variants}
    per_question = []

    if args.debug:
        header = f"{'#':<4}"
        for v in variants:
            header += f"{v[:8] + '@1':<12}{v[:8] + '@5':<12}"
        print(f"\n{header}question")
        print("-" * 96)

    for i, item in enumerate(questions, start=1):
        query = item["question"]
        keywords = item["keywords"]
        searched = rewrites[query] if rewrites else query

        results = retrieve_variants(
            searched,
            book_id=args.book_id,
            top_k=args.top_k,
            retrieve_k=args.retrieve_k,
            use_reranker=args.rerank,
            search=args.search,
            fusion=args.fusion,
        )

        row = {"question": query, "keywords": keywords, "scores": {}}
        if rewrites:
            row["searched_for"] = searched
        for v in variants:
            s = score(results[v], keywords)
            row["scores"][v] = s
            for m in METRICS:
                totals[v][m].append(s[m])

        per_question.append(row)

        if args.debug:
            line = f"{i:<4}"
            for v in variants:
                s = row["scores"][v]
                line += f"{('hit' if s['hit@1'] else '-'):<12}{('hit' if s['hit@5'] else '-'):<12}"
            print(f"{line}{query[:50]}")
            if rewrites:
                print(f"      searched for: {searched[:90]}")

            missed_everywhere = all(row["scores"][v]["hit@5"] == 0.0 for v in variants)
            if missed_everywhere:
                roots = [keyword_root(k) for k in keywords]
                top = results[variants[0]]
                preview = top[0]["text"][:110].replace("\n", " ") if top else "(nothing retrieved)"
                page = top[0].get("page_number") if top else None
                print(f"      roots={roots}")
                print(f"      top chunk (p.{page}): {preview}...")

    n = len(questions)
    metrics = {
        v: {m: (sum(totals[v][m]) / n if n else 0.0) for m in METRICS}
        for v in variants
    }
    return {"metrics": metrics, "questions": per_question, "n": n}


def print_metrics(result: dict) -> None:
    print("\n-- results " + "-" * 32)
    print(f"  {'metric':<8}" + "".join(f"{v:<12}" for v in result["metrics"]))
    print("  " + "-" * 32)
    for m in METRICS:
        label = "MRR" if m == "mrr" else m
        row = "".join(f"{result['metrics'][v][m]:<12.3f}" for v in result["metrics"])
        print(f"  {label:<8}{row}")

    if len(result["metrics"]) == 2:
        gains = {
            m: result["metrics"]["reranked"][m] - result["metrics"]["retrieval"][m]
            for m in METRICS
        }
        best = max(gains.values())
        verdict = "earns its place" if best > 0.02 else "is not measurably helping"
        print(f"\n  Reranker {verdict} on this corpus (best gain {best:+.3f}).")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate retrieval quality against Qdrant.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--questions", default="eval/questions.json",
                        help="Question set JSON (default: eval/questions.json)")
    parser.add_argument("--book-id", type=int, default=None,
                        help="Restrict retrieval to one book (default: whole corpus)")
    parser.add_argument("--top-k", type=int, default=5,
                        help="Ranked list length that gets scored (default: 5)")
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
                        help="Per-question hits, with keyword roots on a total miss")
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

    config = collect_config(args)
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

    rewrites = load_rewrites(questions, config["rewrite"]) if args.rewrite else None
    result = evaluate(questions, args, rewrites)
    result = {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "config": config,
        **result,
    }

    print_metrics(result)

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
