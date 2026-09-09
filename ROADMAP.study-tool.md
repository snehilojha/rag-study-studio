# Roadmap

> Assessment: 2026-08-23 · Scope revised: 2026-08-24
> Sole active project. `rag_assistant` was archived 2026-08-23; its evaluation
> harness lives in `eval/`.

## Where this stands

The layering is good — `routers` / `services` / `prompts` / `llm_providers` is the right
shape. What separates it from finished is that several things quietly don't work, and
there is no measurement of anything.

The scope revision below removes roughly a third of the original problem list rather than
deferring it. What remains is a weekend of correctness work, then the evidence layer.

---

## Product scope (decided)

**This is a structured reader with retrieval on top — not a content generator.**

The book already explains its topics, and it was written by someone who thought about them
for a year. Generating a paraphrase of that from three retrieved chunks produces something
worse than the source. So:

| Feature | Decision |
|---|---|
| Chapter / topic navigation | **Keep** — from the PDF's own table of contents, levels 1 and 2 |
| Generated theory / practical content | **Cut** — the source text is better than the generation |
| Topic reader view | **Build** — clicking a topic shows the book's own text for that page range |
| Q&A scoped to a topic or book | **Keep** — this is where retrieval earns its place |
| Concept graph | **Keep** — the one thing the source text cannot give you directly |
| Quiz | **Cut** — models exist, nothing else does. Delete the tables |

The reasoning behind cutting generation applies to the quiz too, but weakly: a quiz is not
a paraphrase of the text, it is a different artifact. It stays cut for now on scope
grounds, not principle. Revisit only after the graph and reader are solid.

### Why the TOC, and not an LLM

Measured across the sample library:

| Book | L1 | L2 | L3 |
|---|---|---|---|
| Data Science from Scratch | 30 | 154 | 55 |
| Designing ML Systems | 19 | 60 | 98 |
| Practical Statistics | 10 | 64 | 175 |
| mml-book | 3 | 20 | 81 |
| ISLR | 1 | 12 | — |
| Burkov 100-page ML | 1 | 1 | 3 |

`pdf_extractor.py:57` filters `entry[0] == 1` and discards the rest, and then an LLM call
per chapter invents topics with hallucinated page numbers — while accurate, page-exact
sub-headings sit in the file already parsed.

TOC quality is bimodal, so the fallback has to be honest: when the TOC is thin (ISLR,
Burkov), present chapters only, or the book flat, and say so in the UI. Do not fabricate a
hierarchy.

---

## Architecture decisions (locked)

- **SQLModel / SQLite — keep.** Load-bearing for `ConceptEdge` (a typed graph, queried in
  both directions) and for future progress state. Cascade deletes already work. Cost is
  near zero: SQLite is a file.
- **Qdrant — keep the library, drop the server.** `qdrant-client` 1.18.0 supports embedded
  mode via `QdrantClient(path=...)`; local `query_points` and sparse vectors are both
  present. Kept because switching costs more than it returns, not because it is necessary
  at this scale — payload filtering and filter-based deletion are the real wins.
- **Docker — drop.** `docker-compose.yml` runs one third-party image and nothing else.
  With embedded Qdrant the project becomes `pip install -r requirements.txt && uvicorn`.
  If the deployment signal is wanted later, add a real Dockerfile for the app — a
  different and better artifact.
- **`rag_assistant` — archived.** Everything worth taking has been taken.

---

## The work, in order

### 1. TOC-derived chapters and topics — M

Rewrite `services/pdf_extractor.py` to build both levels from `doc.get_toc()`:
level 1 → `Chapter`, level 2 → `Topic`, with real page ranges derived from the next
entry's start page. Delete the `^chapter\s+\d+` heuristics and the pdfplumber chapter
fallback (keep pdfplumber only for text extraction).

Delete `services/topic_service.py` and `prompts/topic_extraction.py` entirely.

Fallback when the TOC has fewer than ~3 level-1 entries: one synthetic chapter spanning
the book, no topics, and a flag on `Book` so the UI can say so.

**Done when:** ingesting a book makes zero LLM calls and finishes in seconds.

### 2. Cut theory and practical end to end — M, mostly deletion

- Backend: `prompts/theory.py`, `prompts/practical.py`, `get_theory` / `get_practical` in
  `services/rag_service.py`, both `/study` endpoints in `routers/study.py`
- Frontend: `TheoryView.tsx`, `PracticalView.tsx`, their store slices in
  `useStudyStore.ts`, their client methods, `TheoryContent` / `PracticalContent` types
- `routers/study.py` keeps only `/study/connections/{topic_id}`

**Needs an explicit green light — this removes working code.**

### 3. Topic reader view — M, new feature

The replacement for what item 2 deletes. `GET /topics/{topic_id}/text` returns the book's
own extracted text for the topic's page range (`extract_text_for_pages` already exists),
and the Study page renders it with Q&A scoped alongside.

**Done when:** clicking a topic shows the book, not a paraphrase of it.

### 4. Quick correctness fixes — S

| Fix | Where |
|---|---|
| `max_tokens=1024` caps structured output mid-JSON, causing 500s. Make it per-call, default 4096+ | `llm_providers/anthropic_provider.py:11`, `openai_provider.py:13` |
| No asymmetric query prefix. `embed_query` is a bare wrapper around `embed_texts`, so queries and passages encode identically — `snowflake-arctic-embed-l` expects a query prefix. Verify against the model card, then apply it to queries only | `services/embedder.py:58` |
| `unload_model()` in a `finally` clears the `lru_cache`, so the next request reloads the model from disk. Remove it | `routers/books.py:150` |
| Cache keys are `theory:topic_5`; SQLite reuses primary keys after deletion, so a new topic can inherit a deleted one's cached content. Namespace by book id + content hash, purge on delete | `services/rag_service.py:30` |

The cache fix shrinks with item 2 — only `connections` remains cached — but the collision
is real and still applies.

### 5. Chunker rewrite — M

Two defects in `services/chunker.py`:

- `CHUNK_SIZE: 500` is consumed as characters (`len(word) + 1`) while `CHUNK_OVERLAP: 50`
  is consumed as words. Real behaviour is ~125-token chunks at ~50% overlap — and the
  archived project measured 128-token chunks as the worst configuration it tested.
- `page_number += 1` per chunk (`chunker.py:38`) makes page numbers a chunk counter.
  Every citation in the Q&A panel is fiction.

Port the technique from `eval/reference/ingest_faiss.py`: tokenize into a global stream
with a parallel token-to-page map, slide a window, record the page each chunk starts on.
Adapt for per-chapter chunking and `chapter_id`.

Also add retrieval-time deduplication — with overlapping chunks, adjacent hits put
near-duplicate text in the context window. Naive prefix matching beats nothing.

### 6. Embedded Qdrant, delete Docker — S

`QdrantClient(path=settings.QDRANT_PATH)` in `services/vector_store.py:25`, drop
`QDRANT_URL` / `QDRANT_API_KEY` from config, delete `docker-compose.yml`, update the
README run instructions. Requires re-ingestion — local mode uses a different on-disk
format than the server.

### 7. Concept graph pre-filter — S

`_extract_candidate_topics` pairs a topic against *every* other topic in the book, then
sends all pairs in one capped call. On a 100-topic book that is 99 pairs per topic, and the
response truncates long before it finishes. Rank candidates by embedding similarity and
send only the top ~10.

### 8. Rewire the eval harness — M

`eval/reference/evaluate_faiss.py` holds the metric logic (P@K, MRR, stem-truncated
keyword matching); replace its FAISS `retrieve()` call with
`services.vector_store.search_chunks` and drop the index-loading path.

Then re-run the chunk-size and overlap sweeps against this stack. The numbers in
`eval/EXPERIMENTS.md` describe `all-mpnet-base-v2` on FAISS with no reranker and do not
transfer.

This is what makes item 5 defensible with numbers rather than assertion — and it should
settle the open BM25 question below.

**Baseline first:** run it before item 5 lands, so the chunker fix has a before-and-after.

### 9. Resolve BM25 — S or M

`services/vector_store.py:113` and `:177` both pass `SparseVector(indices=[], values=[])`.
Qdrant's `Modifier.IDF` weights sparse vectors you supply; it does not tokenize payload
text for you. The sparse leg contributes nothing, fusion is dense-only, and
`routers/qa.py:55` advertises hybrid search in the public API docs.

Implement it with `fastembed`'s `SparseTextEmbedding`, or delete the path and the claims.
No third option. Decide with item 8's numbers.

### 10. Async ingestion — M

Now one slow stage (embedding) instead of many, since item 1 removes the per-chapter LLM
calls — but `routers/books.py:39` still blocks an HTTP worker for the whole pipeline, and a
timeout strands a book in `processing` forever.

`BookStatus` already has `pending / processing / ready / failed`; the model anticipates
async and the code does not. Return 201 immediately, run the pipeline in a
`BackgroundTask`, poll status, emit per-stage progress.

### 11. Evidence layer — L

- **Tests.** There are none. Priority targets: TOC parsing across the sample library
  including the thin-TOC fallback, chunk boundaries and page mapping, cascade deletes,
  JSON parsing of LLM responses.
- **CI.** Lint, typecheck, tests on push.
- **README.** Currently three lines. This is the single largest credibility gap — the
  archived project had 395 lines with an architecture diagram, an API reference, and a
  results table.
- **Migrations.** `create_all()` only; any schema change means deleting `db.sqlite`.
  Alembic, or accept it and say so.

### 12. Other Tier 1 hygiene — S each

- No timeouts or retries on LLM calls — one transient 529 fails an ingest with no resume
- Structured output is regex-stripped fences plus `json.loads` in three services; use
  tool-use / JSON schema and delete `_parse_json`
- Streaming for Q&A (only remaining long generation after item 2)
- Drop the `QuizQuestion` / `QuizAttempt` tables

---

## Resolved by the scope change

Recorded so they are not re-investigated:

| Was | Now |
|---|---|
| Topic page ranges hallucinated by the LLM (`topic_service.py:57`) | TOC supplies real pages |
| Bare `except:` in chapter heuristics (`pdf_extractor.py:36`) | The heuristic path is deleted |
| Chapter detection fails on books not saying "Chapter N" | TOC-driven, with an honest fallback |
| Ingestion takes minutes (N LLM calls) | Seconds; embedding is the only slow stage |
| Theory/practical retrieve on a bare topic title, 6 chunks reranked to 3 | Feature deleted |
| Multi-book RRF worth porting from `rag_assistant` | Not a port — Qdrant gives cross-book search by omitting the `book_id` filter |

---

## Deferred

- **Progress state / spaced repetition.** The thing that would make this a study tool
  rather than a reader. The data model is most of the way there already.
- **Multi-book retrieval in the UI.** Backend is one filter away; the concept graph
  spanning books is the interesting version.
- **Inline citation markers** anchored in the prose rather than a separate source list.

---

## Sequencing note

Items 1–7 are roughly a weekend and land the scope change. Item 8 converts the retrieval
decisions from guesses into numbers — run its baseline before item 5. Items 10–12 matter
once books are being ingested regularly.

Item 11 is what makes the work legible to anyone else, and it is the cheapest tier here.
