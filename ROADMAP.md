# Roadmap

> Updated 2026-12-20. This replaces the two earlier plans. Both are still in git:
> `git show 43574a8:ROADMAP.md` (the Federal Register plan) and
> `git show 43574a8:ROADMAP.study-tool.md` (the original study tool).

## What this project is

A question-answering system over documents, where **how reliable the answers are
is measured, not assumed**.

Today it answers questions about one PDF book, *Data Science from Scratch*, and
cites page numbers. The work ahead is mostly on the measuring side: how often the
search finds the right passage, how often the answer is right, and whether a
change to the code made either of them better or worse.

## The order of work

| Stage | What | Status |
|---|---|---|
| 1 | Fix what's already here | **In progress** |
| 2 | Build the full evaluation harness | Next |
| 3 | Parallel ingestion | After that, if it turns out to be needed |
| Feature | Study across all your books at once | Planned, not scheduled yet |
| Feature | Follow-up questions in the Q&A chat | Planned, not scheduled yet |
| Later | A live corpus: Federal Register, then arXiv | Deferred, not cancelled |

The corpus stays the book through stages 1 to 3. It is an easier test than
regulatory text: one document, nothing in it goes out of date, and the language
model has probably seen it before. It is good enough to build and check the
harness on, and it avoids changing the corpus and the code at the same time.

---

## Stage 1: fix what's already here

### Done

- The embedding model and the reranker run on the GPU
- The same chunk gets the same ID on every ingest, so ingesting again overwrites
  chunks instead of duplicating them
- Result files record everything that affects a score, and `--compare` warns when
  any of it differs
- Metrics are named for what they measure (hit@k, not P@k)
- The server logs what each question searched for, found and kept
- Both scores in an evaluation come from the same search
- A fresh baseline: `eval/results/baseline-2026-12-20.json`
- Chunks keep their ID, page and chapter through the reranker
- Questions get the prefix the embedding model expects (reranked hit@1 0.80 to 0.85,
  MRR 0.838 to 0.900)
- Keyword search works, and `--search` compares meaning, keywords and both. No gain
  on this book yet: after the reranker all three score the same, and keyword search
  ranks the index pages highly
- `ingest.py --reindex` rebuilds a book's search data without touching its chapters,
  topics or quizzes
- The contents and index pages are no longer indexed. They were 5% of the chunks but
  26% of the search results. Reranked hit@1 0.85 to 0.90, MRR 0.900 to 0.925, the same
  in all three search modes
- Words the PDF cuts across a line break ("particu‐ larly") are joined back together.
  Reranked hit@1 fell 0.90 to 0.80 because every chunk boundary moved, not because of
  the joined words: with the old boundaries kept, the scores matched exactly
- Hybrid search gives the same results on every run: the two lists are merged by
  scaled score (DBSF) instead of by position (RRF), which tied often. Scores after the
  reranker are unchanged; `--fusion rrf` still measures the old merge
- Citations come from the retrieved chunks, not from the language model. It cites
  chunks by number; the code fills in the chapter, book and the page the quote is on,
  shown as the printed page number. On the 20 questions: chapter right 0/44 to 30/30,
  quote on the PDF page cited 21/44 to 30/30
- Deleting a book clears its cached lessons, so a book uploaded after it can't be
  shown them. SQLite gives the new book the same IDs, and the cache was keyed by
  topic ID alone. Re-indexing a book clears its cache too
- The evaluation can search the way the app does: `--rewrite` rewrites each
  question first and saves the rewrites so reruns match. On the 20 questions the
  rewrite costs a little (reranked hit@1 0.80 to 0.75, MRR 0.875 to 0.829) and
  adds about 1.3 seconds per question. Follow-up questions, its main job, are
  in the larger question set: rewritten as typed, 1 of 8 finds a full answer in the
  top 5, because the rewrite can't know what "it" is
- The frontend shows what went wrong and offers to try again, the book map survives a
  refresh, and the Q&A chat keeps your question while it waits. Each lesson is
  requested once instead of up to four times
- Answers and lessons are formatted: paragraphs, numbered steps and code blocks. On
  the 20 questions every citation is still correct (36/36)
- The book map connects ideas instead of listing topics: pick an idea to see what it
  builds on and where it's used, or a chapter to see what it needs from earlier ones.
  One model reads the book once, in the background, with its own model settings
- The list of lessons shows printed page numbers, as citations do
- Lessons are written from their topic's own text, not from a search for its title.
  Before, 36 of the 147 lessons used none of their own text, and 115 were written
  mostly from other topics. A topic of under 30 words is shown as it is

### The idea map, next

- Long chapters may teach more than the 7 ideas the read asks for. In the second book
  tested, every chapter hit that limit
- Show what an idea turns into when it comes back: what stays the same and what
  changes, on the map and inside the lesson
- Connected Topics on the lesson page still has two bugs: topics that share a title
  get mixed up, and a link can point the wrong way

### Q&A

Suggested questions should fit the topic, and answers should appear as they're written.

### Smaller fixes

Token usage, configuration, provider settings and the first automated tests.

**Done when** the fixes are in, and every one that touches search has a
before-and-after run.

---

## Stage 2: the evaluation harness

`eval/evaluate.py` scores search only. It started with 20 questions, judged by
whether keywords appear in the chunk. This stage builds the rest.

**First finding (2026-12-27):** scored by marked passages, the reranker makes the
order worse. It moves the first full answer up for 3 of 48 questions and down for 16.
**Fixed 2026-12-28:** it reads chunks in pieces and counts search's score too, so a
full answer comes first for 41 of 48 questions, up from 27.

| # | Item |
|---|---|
| 2.1 | A larger question set (about 60) that marks the exact passages that answer each question, and includes questions the book can't answer. **Done**: `eval/questions_v2.json`, 64 questions |
| 2.2 | recall@k and nDCG, which need those marked passages. **Done** |
| 2.3 | Tokens, cost and time recorded for each step of a question |
| 2.4 | Answers scored by a second language model acting as judge, saved separately from the search scores |
| 2.5 | The judge checked against human labels |
| 2.6 | Automated runs: a small one on every pull request, with no network or API keys, and a full one on a schedule |
| 2.7 | A report for each run, and a page showing scores across runs |

**Done when** a code change can be judged by its effect on search, answers, cost
and speed, each with a number behind it.

### Rules for this stage

- **Search scores and answer scores are never averaged together.** A good answer
  from a bad search and a bad answer from a good search are different failures.
- **Correct passages are marked by their position in the document, never by chunk
  ID.** Chunk IDs change with the chunk size, and comparing chunk sizes is one of
  the things the harness is for.
- **The judge is never the model that wrote the answer.** Both are recorded in
  every result file.
- **The judge gives separate scores**: is it supported by the passages, is it
  correct, are the citations right, and did it refuse when it should have. One
  overall "quality" score can't be checked.
- **A judge score is always shown with how often the judge agrees with a human**
  (Cohen's kappa, from 75 to 100 hand-labelled answers). Below about 0.6, the
  report says the judge can't be trusted on that score.
- **Changing the judge or its instructions means checking it against humans again.**
- **Speed is reported as p50, p95 and p99**, not as an average.

---

## Stage 3: parallel ingestion

Split a book into parts, chunk and embed the parts at the same time, and write
them all to the same collection.

This comes last because it makes ingestion faster, not answers better. The first
step is to time each part of ingestion. If it isn't slow enough to matter, this
stage gets dropped.

Chunk IDs already depend only on the book, the chapter, the position and the chunk
settings, so parts can be written in any order without creating duplicates.

**Done when** a parallel run stores exactly the same chunks as a normal one, gets
the same evaluation scores, and is measurably faster.

---

## Feature: study across all your books

The original idea behind the app: upload several books on one subject, say five
data science books, and ask questions across all of them. Gradient descent is the
same concept in every book, so one answer can draw on the best passages from each,
with each book's own wording, examples and code.

Part of it already works:

- Search can cover every book: `book_id` is optional, and without it Qdrant
  searches all chunks
- Each citation records which book it came from

What's missing:

- An "all books" choice in the Q&A tab. Today the app always sends the open book's ID
- The book's title next to each page number, since "p. 94" means nothing without it
- Lessons and practice built from all books, not only the topic's own book. Topics
  belong to one book, so this needs a way to find the same concept in the others,
  for example by searching all books for the topic's title
- A measurement: do more books give better answers, or do near-identical passages
  from five books crowd each other out of the top 5? The evaluation harness can
  answer that by running the same questions on one book and on several

**Done when** a question can be asked across all books, each citation names its
book, and the harness shows whether adding books helped.

---

## Feature: follow-up questions in the Q&A chat

The Q&A tab looks like a chat but has no memory: the screen keeps earlier
messages, but only the new question is sent. A follow-up fails today:

```
1st question : What is gradient descent?
follow-up    : Can you show me the code for it?
rewritten to : Code examples for implementation in programming.
chunks kept  : pages 15, 15, 36, 14, 37   (the Preface, about typing conventions)
```

The plan:

- The frontend sends the last few questions and answers (about 3) with each new
  question
- The rewrite step gets them, so "the code for it" becomes "Python code for
  gradient descent". The answer step may get them too, so replies follow on
- **The rewrite runs only when there is something to resolve**: earlier messages
  or a topic. A first question with neither is searched as written. The evaluation
  found the rewrite costs a little on standalone questions (reranked hit@1 0.80 to
  0.75) and adds about 1.3 seconds, so skipping it there loses nothing
- Follow-up pairs go into the question set (Stage 2.1), so the harness can measure
  whether the rewrite with history finds the right passage

**Done when** a follow-up finds the same passage the full question would, and a
standalone question scores the same as the plain evaluation run.

---

## Later: a live corpus

The longer-term goal is documents that change: the **Federal Register** (EPA and
FDA rules and notices) first, then **arXiv**.

They make a harder and more useful test than a book. Rules get amended and papers
get revised, but the old version stays in the collection looking just as
convincing. A good system has to find the current one.

One rule is already settled: **a snapshot of the documents never changes once it
is made.** New documents mean a new snapshot. Otherwise there is no way to tell
whether a score moved because of the code or because of the documents. That also
makes a new kind of report possible: the same code on two snapshots, showing what
moved.

The full plan for this, including sources, snapshot design and phases, is in git:
`git show 43574a8:ROADMAP.md`.

---

## Where the numbers live

Run records in `eval/results/` are the source of truth. Reports and dashboards are
only views of them, and follow the same rules as `--compare`:

- Runs on different documents never share a trend line
- Settings that changed between two runs are marked on the chart
- A judge score below the trust threshold is greyed out, with its agreement shown

The reports will be static pages generated from the run records, not a server.
MLflow was considered and rejected, because it would plot runs on different
documents as one trend.

---

## Not decided yet

- **The study features** (lessons, practice, idea map). They stay for now.
- **Reliability shown next to each answer**, based on the kind of question asked.
  It could come at the end of stage 2 or wait for the live corpus.
- **Running Qdrant without Docker.** It was planned earlier and isn't scheduled.

## Out of scope for now

Fine-tuning, agentic retrieval, query planning, streaming ingestion, monitoring of
live traffic, and sources without a public API.
