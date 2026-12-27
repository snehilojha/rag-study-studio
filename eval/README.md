# Retrieval Evaluation

Measures how well the search finds the passages that answer a set of questions.

## Provenance

These artifacts came from the `rag_assistant` project (github.com/snehilojha/rag-assistant),
which was archived on 2026-08-23 and folded into this one. In that repo `eval/` was
gitignored, so `questions.json` and the baseline metrics existed only on local disk.
They are tracked here.

## Contents

| Path | What it is | State |
|---|---|---|
| `questions_v2.json` | 64 questions with the exact passages that answer them | Used by default |
| `questions.json` | 20 questions with hand-annotated relevance keywords | For comparing with older runs |
| `evaluate.py` | Runs the searches, saves and compares results | |
| `passages.py` | The scoring: finds passages and chunks in the book's text | Tested by `tests/test_eval_scoring.py` |
| `rewrites.json` | The LLM's rewrite of each question, saved by `--rewrite` | Made by the harness |
| `EXPERIMENTS.md` | Prior experiment log — chunk size and overlap sweeps | Historical |
| `results/rag_assistant_baseline.json` | Baseline metrics from the FAISS stack | Historical |
| `results/overlap_comparison.json` | Raw overlap sweep output | Historical |

## The larger question set

`questions_v2.json` holds the 20 questions from `questions.json`, 28 new ones, 8
follow-ups with the chat before them, and 8 the book can't answer. Each has an expected
answer and the passages that support it.

- **A passage is marked by its PDF page and its first and last words**, never by chunk
  ID, so the marks still hold when the chunk size changes.
- **`answers`** means the passage is enough to answer the question by itself.
  **`helps`** means it is related but not enough.
- Working code counts as `answers` when the question asks how to do something, and as
  `helps` when it asks how something works.

A separate AI grader that saw only the questions and the book checked the answers and
passages of all 64, and its fixes are in. A person checked the expected answers of 30.

## Important: the historical numbers do not describe this system

`EXPERIMENTS.md` reports results measured on a different stack:

- `all-mpnet-base-v2` embeddings, 384-token chunks, FAISS `IndexFlatIP`, no reranker

This project runs `snowflake-arctic-embed-l` against Qdrant with a cross-encoder
reranker and LLM query rewriting. The conclusions do not transfer. Treat the file as a
record of *method*, not of *results*, and re-run the sweeps against this stack.

Two known caveats on the historical numbers:

1. The chunk-size experiment (Experiment 1) looks sound.
2. The overlap experiment (Experiment 2) ran with a broken monkey-patch that was fixed
   afterward without re-running the sweep. Treat those conclusions as unverified.

## The harness

`evaluate.py` scores retrieval against this stack. Run it from the repo root:

```
python eval/evaluate.py
python eval/evaluate.py --debug
python eval/evaluate.py --search dense
python eval/evaluate.py --fusion rrf
python eval/evaluate.py --rewrite
python eval/evaluate.py --output eval/results/baseline.json
python eval/evaluate.py --compare eval/results/2026-12-27-passages.json
python eval/evaluate.py --questions eval/questions.json
python -m unittest discover tests
```

Requires Qdrant reachable at `QDRANT_URL` and at least one book with
`status=ready`. It scores retrieval only and never calls an LLM unless
`--rewrite` is given, so it runs even while the generation path is broken.

Two variants are measured on every run:

| Variant | Path | Answers |
|---|---|---|
| `retrieval` | `search_chunks(top_k=12)`, first 5 | What does the vector store find on its own? |
| `reranked` | the same 12 chunks, then `rerank(5)` | What does the app actually show? |

The gap between them is the cross-encoder's contribution. The archived harness
had no reranker and could not measure it.

### What the scores mean

A chunk **answers** a question when it holds at least 70% of a passage marked
`answers`. Chunks cut some passages in two, so asking for all of it would leave
some questions with no chunk that could ever count. Read by hand, chunks holding
50 to 70% often lacked the point of the passage.

| Score | What it says |
|---|---|
| hit@1, hit@3, hit@5 | How often a chunk that answers the question is in the first 1, 3 or 5 |
| MRR | How high the first one is: 1 for 1st place, 0.5 for 2nd, 0.33 for 3rd |
| recall@5 | The share of all marked passages, `answers` and `helps`, that the first 5 chunks hold |
| nDCG@5 | How close the order is to the best possible one, where an `answers` passage counts three times a `helps` one |

Each run also says for how many questions a full answer is anywhere in the 12
chunks. When it is there but not in the top 5, the order is the problem and not
the search. If no chunk in the book could answer a question, the run names it.

Three groups are scored apart:

- **Questions about the book** (48).
- **Follow-ups, written out in full** (8): the best a chat history could do.
- **Follow-ups, as typed** (8): what the app searches for today, since it doesn't
  send the earlier messages.

The 8 questions the book can't answer are skipped. They test whether the answer
admits it, which needs the judge.

`--compare` names every question whose first full answer moved, up or down.

### Settings

`--search` picks how the 12 chunks are found: `dense` (meaning only), `sparse`
(BM25 keywords only) or `hybrid` (both, the default and what the app uses).
`--fusion` picks how `hybrid` merges the two lists: `dbsf` (scaled scores, the
default and what the app uses) or `rrf` (positions; it ties often, so its order
can change between identical runs). Both are saved in the result file, and
`--compare` warns when two runs differ. Files from before `--fusion` existed are
treated as `rrf`, which is what they used.

`--rewrite` searches the way the app does. The app rewrites each question with
the LLM before searching ("Define degree centrality?" becomes "Definition of
degree centrality in network analysis."), and the reranker scores against that
rewrite too. Without the flag, the eval searches with the question as written.
Relevance is still judged by the original question, so the two runs differ only
in what was searched for.

The LLM can word the same question differently on each call, so the first
`--rewrite` run saves its rewrites in `rewrites.json` and later runs reuse them:
they cost nothing and search the same text. Saved rewrites are filed under the
provider, the model and a hash of the rewrite prompt and code, so changing any
of those makes fresh ones. The result file records that name as `rewrite`, and
`--compare` warns when two runs differ in it. The eval rewrites without topic
context, like a question asked across the whole book.

Queries embed through `services.embedder`, so changes there — the query
prefix, for one — show up in the numbers without touching this
file.

## Comparing runs honestly

Every result file records the config that produced it: embedding model, chunk
size and overlap, `top_k`, the book filter, the relevance thresholds, and the
corpus. `--compare` checks that config against the current run and prints a
loud drift warning when they differ, because a delta across two different
systems is not attributable to anything.

Pointed at a file in `results/` that predates this harness, `--compare` refuses
outright.

## What was actually reused

Roughly 60 of the 229 lines in the original FAISS script (`evaluate_faiss.py`,
removed 2026-12-20; still in git at commit `e52cc35`, under `eval/reference/`):

- the metric definitions — hit@1/3/5 and MRR by first relevant chunk
- `MATCH_THRESHOLD = 0.67` and `MIN_ROOT_LEN = 5`, and the reasoning behind
  them: strict AND-matching produced false negatives on correct retrievals
- keyword presence as the relevance signal, which is what makes the harness
  cheap enough to run on every change

Everything else was FAISS index loading, CLI plumbing, and per-book indices —
none of which map onto a single Qdrant collection with a payload filter.

One function was deliberately **not** ported. `print_comparison` hardcoded
`chunk_size == 384` and printed a delta against `all-mpnet-base-v2` numbers from
a different corpus. It produced a rigorous-looking comparison that meant
nothing. `--compare` is its replacement, and it fails loudly where the original
failed silently.

The real asset here was never the code — it was `questions.json`.
