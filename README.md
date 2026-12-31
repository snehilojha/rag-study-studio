# rag_powered_study_tool

A retrieval-augmented QA system with a measurement harness attached to it.

> **Status:** a working PDF question-answering app. Its known defects are being
> fixed one at a time, each checked against a saved baseline. A full evaluation
> harness is being built. The plan is in [ROADMAP.md](ROADMAP.md).

![The idea map with chapter 18, Neural Networks, picked: blue lines run from ideas in chapters 4, 8 and 16 to the ideas in chapter 18 that use them](docs/screenshots/idea-map-chapter.png)

*Pick a chapter and the idea map shows which earlier ideas it needs, with their pages.*

| A lesson written from the book | An answer with page numbers |
|---|---|
| ![A lesson on using gradient descent, with a list of connected topics beside it](docs/screenshots/lesson.png) | ![The question "How does gradient descent minimize a function?" and its answer, which cites pages 94 and 99](docs/screenshots/qa.png) |

---

## What exists today

A full-stack application that ingests a PDF book, indexes it into a hybrid
vector store, and answers questions against it with cited page numbers, plus a
retrieval evaluation harness that scores the pipeline against a set of questions
with the passages that answer them marked.

### Stack

| Layer | Choice |
|---|---|
| API | FastAPI + Uvicorn |
| Persistence | SQLite via SQLModel |
| Vector store | Qdrant (server mode): meaning and keyword search, merged with DBSF |
| Embeddings | `Snowflake/snowflake-arctic-embed-l` (sentence-transformers) |
| Keyword search | `Qdrant/bm25` word lists (fastembed) |
| Reranker | `cross-encoder/ms-marco-MiniLM-L-6-v2` |
| Generation | Pluggable: Anthropic, OpenAI, OpenRouter, Ollama |
| PDF extraction | PyMuPDF + pdfplumber |
| Frontend | React 18 + Vite + TypeScript + Tailwind + Zustand |

### Ingestion pipeline

1. **Extract.** Page-level text from the PDF.
2. **Structure.** Chapters and topics derived from the book's table of contents.
3. **Chunk.** Token-accurate chunking through the embedding model's own
   tokenizer (500 tokens, 50 overlap), with a parallel token-to-page map so
   every chunk records the page it actually started on rather than an estimate.
   Most chunks run onto a second page, so each one also records where every
   page begins inside it, with the number printed on that page.
4. **Embed and upsert.** Each chunk gets a meaning vector and a BM25 word list,
   saved into a single Qdrant collection (`book_chunks`) with a `book_id`
   payload filter for per-book isolation.

`python backend/ingest.py --reindex <id>` rebuilds one book's search data
without touching its chapters, topics or quizzes.

### Query pipeline

`embed -> hybrid search(top_k=12) -> cross-encoder rerank(top_k=5) -> generate`,
with an LLM query-rewriting step ahead of retrieval. Hybrid search runs a
meaning search and a keyword search and merges the two lists with DBSF: each
list's scores are scaled to the same range and added.

The reranker reads each chunk in overlapping pieces of 256 tokens and keeps the best
piece's score, then adds search's score with equal weight. The model still gets the
whole chunks.

Lessons don't search. Each one is written from its topic's own text in the PDF, from
its heading to the next one, and a topic of under 30 words is shown as it is. Only if
that text can't be read does the app search for the topic's title instead.

Citations are built from the chunks, not written by the model. The model sees
the 5 chunks numbered [1] to [5], with no page numbers, cites them by number and
copies one sentence from each as a quote. The code then fills in each citation
from the chunk itself: its chapter and book, and the page the quote is on, shown
as the number printed on that page ("p. 94", not the PDF's 112th page). A quote
that isn't really in its chunk is replaced by the chunk's opening.

Answers and lessons come back as Markdown, and the frontend shows them as
paragraphs, lists and code blocks. HTML and images in them are never rendered.

### Idea map

The book page shows how the book's ideas build on each other across chapters. Pick
an idea to see what it builds on and where it's used, or a chapter to see which
earlier ideas it relies on. Each link has the page and the sentence it comes from.

![The whole idea map for Data Science from Scratch: dots for ideas across 25 chapters, joined by lines, with the ideas that come back most listed beside it](docs/screenshots/idea-map.png)

One model reads the whole book once, chapter by chapter. Each call gets the ideas
found so far and the next chapter, and returns the new ideas and what they rely on.
A link is dropped if its quote isn't in the book. One last call shortens the names,
marks ideas too broad to link, and suggests a few links the book never states, which
the map draws as dotted lines.

- It starts only when you press **Build the map**. *Data Science from Scratch* took
  15 minutes and cost 9 cents.
- It runs in the background and saves after every chapter, so a restart picks up
  where it stopped. The finished map is saved with the book and opens without a model.
- It works from the book's text alone. A "Part" of more than 100 pages is read chapter
  by chapter, and a PDF with no table of contents is read in equal parts.

It has its own model settings (`MAP_*`), because it needs a model that thinks, while
lessons and Q&A need a fast one. Models were compared on 42 hand-picked links between
chapters, one run each, on this one book:

| Model | Links found | Cost |
|---|---|---|
| gpt-4o-mini | 10 | 2.3 cents |
| GPT-6 Luna, low thinking | 28 | 2.5 cents |
| GPT-6.1 Terra, low thinking | 36 | 25 cents |
| **GPT-6 Luna, high thinking** (default) | **39** | 9 cents |

Those runs read the prose without code or headings; the app sends the full page text.
A few links are still weak, and the page says so.

### API surface

| Router | Routes |
|---|---|
| `books` | create (upload + ingest), list, get, delete |
| `chapters` | list by book, get one |
| `topics` | list by book, list by chapter, get one |
| `study` | theory, practical, connections for a topic |
| `qa` | `POST /ask` |
| `connections` | concept graph edges for a book |
| `map` | the idea map or its progress, `POST` to start or carry on the read |

Frontend pages: Home (library + upload), BookMap (idea map + list of lessons), Study
(theory / practical / Q&A / connected topics).

### Data model

`Book`, `Chapter`, `Topic`, `QuizQuestion`, `QuizAttempt`, `ConceptEdge`, `IdeaMap`.

---

## The evaluation harness

`eval/evaluate.py` is the part of this repo the roadmap is organised around. It
scores retrieval only, never the written answer, and calls an LLM only with
`--rewrite`, so it runs even when the generation path is broken.

Two variants are measured on every run:

| Variant | Path | Answers |
|---|---|---|
| `retrieval` | `search_chunks(top_k=12)`, first 5 | What does the vector store find on its own? |
| `reranked` | the same 12 chunks, then `rerank(5)` | What does the app actually show? |

The gap between them is the cross-encoder's contribution. `--search` picks the
search: `dense` (meaning only), `sparse` (keywords only) or `hybrid` (both, the
default and what the app uses). `--fusion` picks how `hybrid` merges the two
lists: `dbsf` (by scaled score, the default) or `rrf` (by position).

### It refuses to compare across drift

Every result file records the config that produced it: embedding model, chunk
size and overlap, `top_k`, the book filter, the relevance thresholds, and the
corpus itself. `--compare` checks that config against the current run and warns
loudly when they differ; pointed at a file predating the harness, it refuses
outright.

That refusal is the idea the rest of the plan builds on: **a delta measured
across two different systems is not attributable to anything.**

```bash
python eval/evaluate.py --debug
python eval/evaluate.py --search dense
python eval/evaluate.py --fusion rrf
python eval/evaluate.py --rewrite
python eval/evaluate.py --output eval/results/baseline.json
python eval/evaluate.py --compare eval/results/2026-12-28-pieces.json
python -m unittest discover tests      # the scoring and the reranker, in a second
```

Requires Qdrant reachable at `QDRANT_URL` and at least one book with
`status=ready`.

### Current scores

48 questions against 290 chunks of *Data Science from Scratch*, from
`eval/results/2026-12-28-pieces.json`. Each question has the exact passages that
answer it marked, and a chunk counts only if it holds at least 70% of one:

| Variant | hit@1 | hit@3 | hit@5 | MRR | recall@5 | nDCG@5 |
|---|---|---|---|---|---|---|
| retrieval | 0.77 | 0.96 | 1.00 | 0.868 | 0.858 | 0.829 |
| reranked | 0.85 | 0.98 | 1.00 | 0.922 | 0.851 | 0.857 |
| reranked, before 2026-12-28 | 0.56 | 0.92 | 0.98 | 0.731 | 0.812 | 0.753 |

**The reranker used to make the order worse.** It read each 500-token chunk whole, and
only about a quarter of a typical chunk is the answer. For "Define latent dirichlet
analysis?" the right chunk scored -10.85 whole, while its answering sentence scored
8.98 alone. Now it reads each chunk in overlapping pieces of 256 tokens, keeps the best
piece's score, and counts search's score for half. The model still gets whole chunks.

| Order of the same 12 chunks | hit@1 | Time per question |
|---|---|---|
| Whole chunks, reranker only (before) | 27 of 48 | 46 ms |
| Search only, no reranker | 37 of 48 | 0 ms |
| Pieces, reranker only | 35 of 48 | 80 ms |
| **Pieces, with search's score (now)** | **41 of 48** | 80 ms |
| `gte-reranker-modernbert-base`, whole, with search's score | 41 of 48 | 340 ms |
| `bge-reranker-v2-m3`, whole, with search's score | 41 of 48 | 754 ms |

Against the old order, the first full answer moves up for 16 questions and down for 1.
Against search alone it is 7 up and 3 down, which could still be luck. With the app's
query rewrite (`2026-12-28-pieces-rewrite.json`) hit@1 goes from 29 to 38 of 48, and
search alone gets 35. All of this is one book, so it may differ on another.

Hybrid search finds more than either half: hit@5 is 1.00 for search alone, against
0.98 by meaning only and 0.96 by keywords only.

**Follow-up questions mostly fail.** Of 8 follow-ups like "Can you show me the code
for it?", a full answer reaches the reranked top 5 for 3 as typed (1 after the query
rewrite, which can't know what "it" is), and for all 8 when the question is written
out in full. That gap is what sending the chat history could win.

What each score means is in [eval/README.md](eval/README.md).

### Earlier scores, by keywords

Runs before 2026-12-27 used 20 questions and counted a chunk as relevant when enough
of the question's keywords appeared in it. That was too generous: on the same 20
questions and the same search results, reranked hit@1 is 0.80 by keywords and 0.45 by
passages. These runs still compare with each other, using
`--questions eval/questions.json`.

20 questions against 290 chunks of *Data Science from Scratch*, with hybrid
search, from `eval/results/2026-12-22-C6.json`:

| Variant | hit@1 | hit@3 | hit@5 | MRR |
|---|---|---|---|---|
| retrieval | 0.85 | 0.90 | 0.95 | 0.887 |
| reranked | 0.80 | 0.95 | 0.95 | 0.875 |

By `--search` mode:

| Search | Search alone (hit@1 / hit@3 / hit@5 / MRR) | After the reranker |
|---|---|---|
| dense (meaning) | 0.80 / 0.85 / 0.90 / 0.835 | 0.80 / 0.95 / 0.95 / 0.875 |
| sparse (keywords) | 0.60 / 0.90 / 0.95 / 0.743 | 0.75 / 0.95 / 0.95 / 0.842 |
| hybrid (both) | 0.85 / 0.90 / 0.95 / 0.887 | 0.80 / 0.95 / 0.95 / 0.875 |

The contents and index pages are not indexed: they list terms word for word, so
they took a quarter of the search results while explaining nothing.

Words the PDF cuts across a line break ("particu‐ larly") are joined back
together. Scores fell after this (reranked hit@1 0.90 to 0.80), but not because
of the joined words: with the old chunk boundaries kept and the words joined,
every score matched the earlier run. Whole words take fewer tokens, so each chunk
now starts and ends somewhere else, and that moved the right chunk from 1st to
2nd on two questions. Moving chunk boundaries alone can shift a score by 0.10, so
20 questions can't tell a small real change from luck.

Hybrid search gives the same results on every run. It used to merge with RRF,
which scores by position: 1st in one list and 2nd in the other ties with 2nd and
1st, and Qdrant returns tied chunks in no fixed order, so hybrid search alone
moved between hit@1 0.80 and 0.85 on identical runs. DBSF merges by scaled score,
which rarely ties. It did no worse after the reranker (0.80 / 0.875 with either).

The app rewrites each question with the LLM before searching; `--rewrite`
measures that (`eval/results/2026-12-27-D3-rewrite.json`). On these 20
questions it costs a little: reranked hit@1 0.80 to 0.75 and MRR 0.875 to
0.829, losing two questions and gaining one. The rewrite adds generic words
("Definition of betweenness centrality in network analysis"), which pulled the
chapter's opening page above the passage about the term itself. Five more
rewrites of every question gave identical scores, so this isn't luck in the
wording. Each rewrite takes about 1.3 seconds (median of 100 calls). The eval
questions all stand on their own, so this doesn't measure the rewrite's main
job: turning a follow-up like "how does it work?" into a full question.

Before the search fixes (`eval/results/baseline-2026-12-20.json`):

| Variant | hit@1 | hit@3 | hit@5 | MRR |
|---|---|---|---|---|
| retrieval | 0.70 | 0.75 | 0.85 | 0.747 |
| reranked | 0.80 | 0.85 | 0.90 | 0.838 |

A chunk counts as relevant when enough of the question's keywords appear in it,
so these numbers are useful for comparing runs, not as a measure of answer
quality. With 20 questions, one question moves a hit rate by 0.05. The earlier
`baseline-2026-08-24.json` matches the December baseline but records fewer settings.

`eval/EXPERIMENTS.md` is inherited from the archived `rag_assistant` project and
measured a different stack (`all-mpnet-base-v2`, FAISS, no reranker). Treat it as
a record of *method*, not of results.

---

## Known defects

These are being fixed in stage 1 of the [roadmap](ROADMAP.md).

**1. Token usage is discarded at the interface.** `LLMClient.generate()` is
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

The idea map uses its own model. These are the defaults, so only the key is needed:

```
OPENROUTER_API_KEY=
MAP_LLM_PROVIDER=openrouter
MAP_LLM_MODEL=openai/gpt-6-luna
MAP_THINKING=high           # low, medium or high; empty for a model that doesn't think
MAP_MAX_TOKENS=24000        # per chapter, and thinking counts towards it
```

## Layout

```
backend/
  routers/       FastAPI route handlers
  services/      chunker, embedder, vector_store, reranker, sections, qa, ingest, rag, idea_map
  llm_providers/ anthropic, openai, openrouter, ollama behind one interface
  prompts/       per-feature prompt templates
  models.py      SQLModel tables
eval/
  evaluate.py    the retrieval harness
  passages.py    how a search result is scored
  questions_v2.json  64 questions with the passages that answer them
  questions.json 20 older questions, scored by keywords
  results/       committed run records
tests/           the eval's scoring, and the reranker
frontend/src/    React app
```

---

## What's next

1. **Fix what's already here** (mostly done): search, citations, caching and the
   frontend are fixed. Smaller items are left, like the token counts above.
2. **Build the evaluation harness** (in progress): search is scored by marked passages.
   Still to come: cost and speed, answer scoring checked against human labels,
   automated runs.
3. **Parallel ingestion**, if ingestion turns out to be slow enough to need it.

A live corpus (Federal Register, then arXiv) is deferred until after that.
Details and reasons are in [ROADMAP.md](ROADMAP.md).
