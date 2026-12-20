# rag_powered_study_tool

A retrieval-augmented QA system with a measurement harness attached to it.

> **Status: mid-pivot.** The code in this repo is a working PDF study tool. The
> plan it is being rebuilt against, a QA system over live regulatory and
> scientific corpora whose reliability is measured and published, is in
> [ROADMAP.md](ROADMAP.md). Scope changed 2026-08-29; **no code has been
> rewritten yet.** Everything under *What exists today* runs. Everything under
> *Planned updates* does not.
>
> **This README is an interim version.** It documents the pre-pivot system so
> the rebuild has a before-picture. It gets rewritten as roadmap item 2.5, once
> the new system exists and there are real numbers behind it.

---

## What exists today

A full-stack application that ingests a PDF book, indexes it into a hybrid
vector store, and answers questions against it with cited page numbers, plus a
retrieval evaluation harness that scores the pipeline against a hand-annotated
question set.

### Stack

| Layer | Choice |
|---|---|
| API | FastAPI + Uvicorn |
| Persistence | SQLite via SQLModel |
| Vector store | Qdrant (server mode, RRF fusion configured) |
| Embeddings | `Snowflake/snowflake-arctic-embed-l` (sentence-transformers) |
| Reranker | `cross-encoder/ms-marco-MiniLM-L-6-v2` |
| Generation | Pluggable: Anthropic, OpenAI, OpenRouter, Ollama |
| PDF extraction | PyMuPDF + pdfplumber |
| Frontend | React 18 + Vite + TypeScript + Tailwind + Zustand + React Flow |

### Ingestion pipeline

1. **Extract.** Page-level text from the PDF.
2. **Structure.** Chapters and topics derived from the book's table of contents.
3. **Chunk.** Token-accurate chunking through the embedding model's own
   tokenizer (500 tokens, 50 overlap), with a parallel token-to-page map so
   every chunk records the page it actually started on rather than an estimate.
4. **Embed and upsert.** Into a single Qdrant collection (`book_chunks`) with a
   `book_id` payload filter for per-book isolation.

### Query pipeline

`embed -> search(top_k=12) -> cross-encoder rerank(top_k=5) -> generate`, with
an LLM query-rewriting step ahead of retrieval.

### API surface

| Router | Routes |
|---|---|
| `books` | create (upload + ingest), list, get, delete |
| `chapters` | list by book, get one |
| `topics` | list by book, list by chapter, get one |
| `study` | theory, practical, connections for a topic |
| `qa` | `POST /ask` |
| `connections` | concept graph edges for a book |

Frontend pages: Home (library + upload), BookMap (concept graph), Study
(theory / practical / quiz / connected topics).

### Data model

`Book`, `Chapter`, `Topic`, `QuizQuestion`, `QuizAttempt`, `ConceptEdge`.

---

## The evaluation harness

`eval/evaluate.py` is the part of this repo the rebuild is organised around. It
scores retrieval only (never generation, never an LLM call), so it runs even
when the generation path is broken.

Two variants are measured on every run:

| Variant | Path | Answers |
|---|---|---|
| `retrieval` | `search_chunks(top_k=12)`, first 5 | What does the vector store find on its own? |
| `reranked` | the same 12 chunks, then `rerank(5)` | What does the app actually show? |

The gap between them is the cross-encoder's contribution.

### It refuses to compare across drift

Every result file records the config that produced it: embedding model, chunk
size and overlap, `top_k`, the book filter, the relevance thresholds, and the
corpus itself. `--compare` checks that config against the current run and warns
loudly when they differ; pointed at a file predating the harness, it refuses
outright.

That refusal is the design idea the whole rebuild extends: **a delta measured
across two different systems is not attributable to anything.**

```bash
python eval/evaluate.py --questions eval/questions.json --debug
python eval/evaluate.py --output eval/results/baseline.json
python eval/evaluate.py --compare eval/results/baseline-2026-08-24.json
```

Requires Qdrant reachable at `QDRANT_URL` and at least one book with
`status=ready`.

### Frozen baseline

One run is committed: `eval/results/baseline-2026-08-24.json`, measured
2026-08-28 against 305 chunks of *Data Science from Scratch*, 20 questions.

| Variant | hit@1 | hit@3 | hit@5 | MRR |
|---|---|---|---|---|
| retrieval | 0.70 | 0.75 | 0.85 | 0.747 |
| reranked | 0.80 | 0.85 | 0.90 | 0.838 |

This is a **provenance record, not a scoreboard.** It describes a stack that is
being dismantled, on a corpus that is being replaced, using keyword-presence
relevance that gives no recall denominator. It is here so the pivot has a
before-picture. Ongoing metrics will not live in this file; see
[ROADMAP.md](ROADMAP.md#where-the-numbers-live) for where they go instead.

`eval/EXPERIMENTS.md` is inherited from the archived `rag_assistant` project and
measured a different stack (`all-mpnet-base-v2`, FAISS, no reranker). Treat it as
a record of *method*, not of results.

---

## Known defects

Carried deliberately, documented rather than quietly fixed, because each one
gets more expensive on the corpus this repo is moving to.

**1. The sparse leg is inert.** `vector_store.py` configures a `bm25` sparse
vector with `Modifier.IDF`, then passes `SparseVector(indices=[], values=[])` on
both upsert and query. The IDF modifier weights sparse vectors you supply; it
does not tokenize payload text for you. Fusion is therefore dense-only, and the
committed baseline is dense + reranker despite the docstrings claiming hybrid.

**2. Reranked chunks are keyed by their text.** `qa_service.py` and
`evaluate.py` both map reranked strings back to payloads via
`{chunk["text"]: chunk}`. On a book that is a shrug; on documents that share
verbatim boilerplate it is a collision waiting to happen. Chunk ids need to be
carried through the reranker.

**3. No asymmetric query prefix.** `embed_query()` is a bare wrapper around
`embed_texts()`. `snowflake-arctic-embed-l` expects a query-side prefix, its
absence is silently costing retrieval quality, and the baseline above includes
that cost.

**4. Token usage is discarded at the interface.** `LLMClient.generate()` is
typed `-> str`, so cost can never be recorded without changing the contract.

---

## Running it

```bash
# backend
# Install torch first. For an NVIDIA GPU (RTX 50 series needs CUDA 12.8+):
pip install torch==2.12.0 --index-url https://download.pytorch.org/whl/cu130
# No GPU: skip the line above; requirements.txt pulls in the CPU build.
pip install -r backend/requirements.txt
uvicorn main:app --reload --app-dir backend

# frontend
cd frontend && npm install && npm run dev
```

Qdrant runs via `docker-compose.yml`. Config lives in `backend/config.py` and
reads `backend/.env`, which is not committed. Required:

```
QDRANT_URL=
QDRANT_API_KEY=
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=          # or the OPENAI / OPENROUTER key for your provider
```

## Layout

```
backend/
  routers/       FastAPI route handlers
  services/      chunker, embedder, vector_store, reranker, qa, ingest, rag
  llm_providers/ anthropic, openai, openrouter, ollama behind one interface
  prompts/       per-feature prompt templates
  models.py      SQLModel tables
eval/
  evaluate.py    the retrieval harness
  questions.json 20 hand-annotated questions
  results/       committed run records
frontend/src/    React app
```

---

## Planned updates

Full detail, with rationale for every decision, in [ROADMAP.md](ROADMAP.md).
The short version: the book comes out, a live corpus goes in, and the
measurement harness becomes the product rather than a side script.

### What changes and why

The corpus moves to the **Federal Register** (EPA and FDA notices, rules,
proposed rules) and later **arXiv**. The reason is *supersession*: a rule is
amended by a later rule, a preprint reaches v3, and the outdated version stays
in the corpus looking equally authoritative. Fine-tuning cannot track that; long
context cannot fix it. It is the case where retrieval is structurally necessary
rather than merely convenient.

The invariant everything hangs from: **a corpus snapshot is immutable and
content-addressed.** "Live" means new snapshots are cut, never that an existing
one is mutated, because otherwise every metric delta becomes un-attributable.

### Phase 0, thin slice

One source, one hardcoded snapshot, end-to-end, to find out early whether the
retrieval problems are as interesting as the roadmap claims.

| # | Item |
|---|---|
| 0.1 | Federal Register fetcher, roughly 1-2k docs, one snapshot on disk |
| 0.2 | Strip the book: study-specific routes, services, tables, and frontend (**destructive**) |
| 0.3 | Generalize the index: `doc_id`, `snapshot_id`, chunk ids carried through the reranker |
| 0.4 | ~20 eval queries with `(doc_id, char_span)` gold labels, incl. unanswerables; **two-annotator agreement pass on the taxonomy before it is frozen** |
| 0.5 | Fix the sparse leg and the query prefix; run the dense / sparse / hybrid sweep |
| 0.6 | recall@k and nDCG in `evaluate.py`, broken down per query form |
| 0.7 | Minimal UI: query, cited answer, retrieved spans |

**Done when** you can ask the Federal Register a question, see what it
retrieved, and point at a number saying whether hybrid beat dense.

### Phase 1, the instrument

| # | Item |
|---|---|
| 1.1 | `LLMResult` contract across all four providers, pricing table, per-stage timing |
| 1.2 | Generation run + LLM judge, scored into a result file separate from retrieval |
| 1.3 | Eval set to ~60 items, with a changelog and an authoring flow |
| 1.4 | Human calibration: label store, Cohen's κ per rubric dimension, gating |
| 1.4b | Query-form classifier: kNN over the query embedding vs LLM few-shot, held-out split, confusion matrix, macro-F1 |
| 1.5 | Reliability panel in the UI, keyed by predicted query form, κ shown beside every number |
| 1.6 | CI tiers 1 (frozen fixtures, every PR, no network) and 2 (nightly, full) |
| 1.7 | Per-run static HTML report |
| 1.8 | Run-history dashboard, regenerated by CI |

Two commitments that shape this phase:

- **Retrieval metrics stay separate from generation metrics.** A good answer
  from bad retrieval and a bad answer from good retrieval are different
  failures and are never averaged together.
- **A judge score is never shown without its agreement with a human beside
  it.** Below roughly 0.6 κ, the surface says the judge is untrustworthy on
  that dimension rather than quietly printing the number.

### Phase 2, generalize

| # | Item |
|---|---|
| 2.1 | `SourcePlugin` interface, extracted from the Federal Register implementation |
| 2.2 | arXiv source |
| 2.3 | Content-addressed snapshot store with manifests |
| 2.4 | **Corpus drift report**: same code, two snapshots, what moved |
| 2.5 | Rewrite this README, once there are real numbers behind it |

The drift report is the most novel output planned here: it measures the thing
production RAG systems actually die of.

### Explicitly out of scope

RBI and SEBI sources (no public API, so brittle scrapers) until Phase 2 lands;
fine-tuning, agentic retrieval, and query planning; real-time or streaming
ingestion; live production telemetry, deferred until there is real traffic to
monitor; and any product surface beyond the QA page and the run-history
dashboard.
