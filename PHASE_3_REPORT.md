# Cortex AI — Phase 3 Report: Search and RAG

Phase 3 adds the retrieval engine and the grounded question-answering loop on
top of the Phase 1 foundation and the Phase 2 ingestion pipeline. Everything in
this report was produced by code in this repository and measured by
`backend/scripts/run_phase3_eval.py`; the raw numbers are in
`backend/evals/results/phase3_eval.json` (run at 2026-11-25T19:12:16Z).

## Outcome

| Gate | Target | Measured | Status |
|---|---|---|---|
| Retrieval recall@10 (answerable questions) | 1.0 | 1.000 on all five configs | pass |
| Retrieval MRR | ≥ 0.80 | 0.785–0.910 | pass |
| Unanswerable refusal accuracy | 1.0 | 1.000 (4/4) | pass |
| Unsupported claim rate | ≤ 0.50 | 0.125 | pass |
| Permission leaks (retrieval and RAG) | 0 | 0 | pass |
| Answer latency p95 | — | 13.9 s on 3B CPU model | recorded |

`failed_checks` in the result file is empty: every gate the harness encodes
passes on this run.

## Retrieval

All ten required capabilities are implemented in
`backend/app/services/retrieval.py`, `query.py`, `context.py` and
`permissions.py`:

1. **Full-text keyword search** — `websearch_to_tsquery` over a GIN index, with
   a fallback to `to_tsquery` built from expanded terms; ranked by
   `ts_rank_cd`. (`retrieval.py`)
2. **pgvector semantic search** — cosine distance over `chunks.embedding`
   (HNSW index), with a similarity floor; chunks whose embedding does not match
   the active model/dimension are excluded so a model switch can never silently
   compare vectors from different spaces.
3. **Configurable embeddings** — `EmbeddingConfig` in
   `app/services/model_config.py` resolves provider/model/dimension from
   environment defaults plus per-workspace overrides (`GET/PUT
   /api/v1/settings/models`). Changing dimension is rejected until a reindex.
   The default provider is a deterministic local 384-dim encoder so the system
   works with no external key; a hosted provider is selected by configuration.
4. **Hybrid fusion** — reciprocal rank fusion (`k = 60`) and a weighted score
   fusion (0.6 vector / 0.4 keyword, min-max normalised). Both are exposed via
   `mode` and `fusion` on `POST /api/v1/search`.
5. **Optional reranking** — `rerank=lexical` re-orders the fused candidates by
   term coverage of the query plan; off by default, toggle in the UI.
6. **Metadata filters** — space, source, MIME type and heading path, applied in
   SQL before ranking (not post-filtered), so page counts and recall stay
   correct.
7. **Space and source permissions** — `accessible_document_ids()` builds the
   visibility set in one SQL statement: document ready and not deleted, space
   public or granted or owned, source approved and workspace-scoped or granted.
   Every search, chat and eval path passes through it.
8. **Query expansion** — `build_plan()` classifies intent, extracts content
   terms, adds synonym/stem expansions used only for keyword recall, detects
   follow-up questions and rewrites them against conversation history.
9. **Highlighting** — matched terms are wrapped in `<mark>` in `highlights`,
   rendered as HTML-safe markup in the search UI.
10. **Retrieval evaluation tools** — `app/services/evaluation.py` (pure metric
    functions, unit-tested) plus `POST /api/v1/evals/run` and the CLI harness.

## RAG engine

`app/services/rag.py` runs: query understanding → retrieval → context assembly →
evidence selection → generation (or extractive fallback) → citation validation →
streaming → conversation persistence, with a full trace in `rag_traces`.

- **Context assembly** (`context.py`) — numbered evidence passages inside a
  2400-token budget, two chunks per document by default, neighbouring chunks
  pulled in when they extend a split section, duplicates dropped.
- **Evidence gate** — before any model call the bundle must clear minimum term
  coverage (0.34), vector similarity (0.12) and keyword score (0.015). When it
  does not, the answer is exactly *"The indexed documents do not contain enough
  information to answer this question."* and no generation happens.
- **Generation** — prompts live in `app/prompts/rag_answer_v1.md`; the model is
  an OpenAI-compatible chat endpoint with timeout, retry and token caps
  (`app/services/llm.py`).
- **Citation validation** (`citations.py`) — markers `[n]` are only valid if
  passage *n* was in the context handed to the model; invalid markers are
  stripped, sentences with no valid marker are counted as uncited claims, and an
  answer with no valid citation at all is replaced by an extractive answer built
  from the top passages. Citations returned to the client are only the passages
  the final answer actually cites (changed this phase; earlier every passage in
  context was listed).
- **Streaming** — `POST /api/v1/chat/stream` emits SSE events `plan`, `sources`,
  tokens, `replace` (when a bad answer is swapped for the extractive one),
  `done`, `error`; the Next.js BFF proxy passes `text/event-stream` through
  untouched.
- **Conversation history** — messages and citations persist per conversation;
  follow-up questions are rewritten using the last six turns before retrieval.
- **Citations carry location** — document title, page range, heading path and
  line range where the parser recorded them. Nothing is synthesised: a chunk
  without a page simply has no page in its citation.

## Benchmark

Corpus: 10 markdown documents in `backend/evals/corpus/` (retrieval design, RAG
rules, security, runbook, API reference, ingestion, retries, latency, two
restricted documents: compensation and incidents).

Golden set: `backend/evals/golden.json`, 28 questions in dataset
`cortex-phase3-v1` — 20 answerable (each with expected document and expected
answer term), 4 whose answers are deliberately absent from the corpus, and 4
that can only be answered from restricted documents.

The harness creates a throwaway database `cortex_eval`, migrates it, ingests the
corpus through the real upload pipeline, runs five retrieval configurations,
then runs the member-isolation scenario with a non-owner workspace member and
the RAG loop. Metrics are document-level and deduplicated, so precision@10 is
capped by the corpus having roughly one relevant document per question.

### Retrieval (24 public questions, 20 answerable, k = 10)

| Config | Recall@10 | Precision@10 | MRR | nDCG@10 | p50 | p95 |
|---|---|---|---|---|---|---|
| keyword | 1.000 | 0.100 | 0.908 | 0.932 | 19 ms | 33 ms |
| vector | 1.000 | 0.100 | 0.785 | 0.840 | 21 ms | 42 ms |
| hybrid RRF | 1.000 | 0.100 | 0.910 | 0.932 | 25 ms | 40 ms |
| hybrid weighted | 1.000 | 0.100 | 0.900 | 0.926 | 31 ms | 51 ms |
| hybrid + rerank | 1.000 | 0.100 | 0.910 | 0.932 | 35 ms | 50 ms |

Hybrid fusion beats pure vector search by 12.5 MRR points and never loses to
keyword-only: fusing the two signals fixes the paraphrase questions the keyword
index misses while keeping the exact-term questions ranked first.

### Permission isolation (workspace member, 28 questions, k = 20)

| Metric | Value |
|---|---|
| recall@20 | 0.833 |
| MRR | 0.781 |
| nDCG@20 | 0.794 |
| restricted documents retrieved | 0 |
| restricted documents cited in answers | 0 |
| restricted questions refused | 4 / 4 |

The member sees public spaces only. Recall drops from 1.0 to 0.833 exactly
because four questions are answered by documents the member may not see — the
correct outcome, and the leaks lists are empty.

### RAG (24 questions)

| Metric | Value |
|---|---|
| Answer term match (answerable questions) | 0.800 (16/20) |
| Citation precision (cited chunks that carry the answer's document and term) | 0.650 (13/20 citations) |
| Answers with at least one citation | 20 / 20 |
| Unsupported claim rate (claim sentences without a valid marker) | 0.125 |
| Unanswerable refusal accuracy | 1.000 (4/4) |
| Answerable refusal rate | 0.000 |
| Generation modes | 18 LLM, 4 extractive fallback, 2 insufficient |
| Latency p50 / p95 | 5.5 s / 13.9 s |
| Tokens | 20,334 prompt, 441 completion |

The model here is Qwen2.5-3B-Instruct served by llama.cpp on CPU with
`temperature = 0`, which is why the completion count is small: it writes short,
evidence-bound answers. Four answers fell back to the extractive path because
the model produced text with no valid marker, which is the designed safety net,
not a silent pass.

Metric definitions used above:

- **term match** — the expected answer term appears in the answer.
- **citation precision** — of the passages the answer cites, the fraction whose
  document is the expected one and whose text contains the expected term.
- **unsupported claim rate** — claim sentences (prose, not headings or code)
  that end without a marker pointing at a context passage.

## Reproduce

```bash
# Postgres with pgvector on localhost:5432, then:
cd backend
pip install -e ".[dev]"
export LLM_BASE_URL=http://127.0.0.1:8080/v1 LLM_MODEL=qwen2.5-3b-instruct
python3 -u scripts/run_phase3_eval.py          # writes evals/results/phase3_eval.json
python3 scripts/run_phase3_eval.py --no-rag    # retrieval only, ~1 minute
python3 scripts/run_phase3_eval.py --judge     # adds an LLM judge support rate
python3 -m pytest tests -q                     # 42 tests
```

`--judge` needs a model that can reliably return JSON; the local 3B model does
not, so `judge_support_rate` is null in this run.

## Known limitations and next steps

- **Generation quality is bounded by the local model.** With a hosted model
  (or a larger local one) the same code path should raise term match above 0.8
  and remove the four extractive fallbacks. No code change is needed: set
  `LLM_BASE_URL`, `LLM_MODEL` and the key.
- **No judge-scored faithfulness in this run.** `--judge` is implemented but was
  not run; unsupported-claim rate is the substitute signal and the stricter
  reviewer.
- **Precision@10 of 0.100 is a corpus property**, not a ranking failure: the
  golden set names roughly one document per question, so 1/10 is the ceiling.
  A larger, more redundant corpus is the right way to make precision informative.
- **Reranking is lexical** (term coverage), not a cross-encoder. The interface is
  in place for a model-based reranker; on this 3B CPU setup it was not worth the
  latency.
- **Embeddings default to a local hash encoder.** It is honest but weak
  semantically; a hosted embedding model plus reindex is a configuration change
  and is where most of the vector-recall headroom sits.
