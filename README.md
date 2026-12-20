# rag_powered_study_tool

A retrieval-augmented QA system with a measurement harness attached to it.

> **Status:** a working PDF question-answering app. Its known defects are being
> fixed one at a time, each checked against a saved baseline. A full evaluation
> harness comes next. The plan is in [ROADMAP.md](ROADMAP.md).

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

`eval/evaluate.py` is the part of this repo the roadmap is organised around. It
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

That refusal is the idea the rest of the plan builds on: **a delta measured
across two different systems is not attributable to anything.**

```bash
python eval/evaluate.py --questions eval/questions.json --debug
python eval/evaluate.py --output eval/results/baseline.json
python eval/evaluate.py --compare eval/results/baseline-2026-12-20.json
```

Requires Qdrant reachable at `QDRANT_URL` and at least one book with
`status=ready`.

### Current baseline

`eval/results/baseline-2026-12-20.json`: 20 questions against 305 chunks of
*Data Science from Scratch*. Search fixes are compared with this run.

| Variant | hit@1 | hit@3 | hit@5 | MRR |
|---|---|---|---|---|
| retrieval | 0.70 | 0.75 | 0.85 | 0.747 |
| reranked | 0.80 | 0.85 | 0.90 | 0.838 |

A chunk counts as relevant when enough of the question's keywords appear in it,
so these numbers are useful for comparing runs, not as a measure of answer
quality. With 20 questions, one question moves a hit rate by 0.05. The earlier
`baseline-2026-08-24.json` has the same scores but records fewer settings.

`eval/EXPERIMENTS.md` is inherited from the archived `rag_assistant` project and
measured a different stack (`all-mpnet-base-v2`, FAISS, no reranker). Treat it as
a record of *method*, not of results.

---

## Known defects

These are being fixed in stage 1 of the [roadmap](ROADMAP.md).

**1. The sparse leg is inert.** `vector_store.py` configures a `bm25` sparse
vector with `Modifier.IDF`, then passes `SparseVector(indices=[], values=[])` on
both upsert and query. The IDF modifier weights sparse vectors you supply; it
does not tokenize payload text for you. Fusion is therefore dense-only, and the
committed baseline is dense + reranker despite the docstrings claiming hybrid.

**2. Reranked chunks are keyed by their text.** `qa_service.py` and
`evaluate.py` both map reranked strings back to payloads via
`{chunk["text"]: chunk}`. Two chunks with identical text collide, so
the wrong page can be attached. Chunk ids need to be carried through the
reranker.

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

## What's next

1. **Fix what's already here** (in progress): search, citations and caching, with
   an evaluation run after each search fix.
2. **Build the evaluation harness**: a larger question set with marked passages,
   answer scoring checked against human labels, cost and speed, automated runs.
3. **Parallel ingestion**, if ingestion turns out to be slow enough to need it.

A live corpus (Federal Register, then arXiv) is deferred until after that.
Details and reasons are in [ROADMAP.md](ROADMAP.md).
