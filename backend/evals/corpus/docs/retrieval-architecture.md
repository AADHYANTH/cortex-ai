# Hybrid Retrieval Architecture

Cortex retrieval has two independent candidate generators that run against the
same permission-filtered document set.

## Full-text branch

The keyword branch uses PostgreSQL full-text search. Queries are parsed with
`websearch_to_tsquery('english', ...)` and OR-ed with an expanded tsquery built
from the query's content terms. Candidates are ranked with `ts_rank_cd` over
the stored `tsvector` column on chunks. When the tsquery yields no rows, the
service falls back to a bounded substring match so short factual lookups still
work.

## Vector branch

The vector branch embeds the query with the workspace's embedding model and
orders chunks by pgvector cosine distance, using the 384-dimension embedding
column. Documents whose recorded embedding model differs from the active one
are excluded from this branch and counted as stale, so vectors from two models
are never compared.

## Fusion

The two ranked lists are fused with reciprocal rank fusion (RRF). RRF scores a
document as the sum of `1 / (k + rank)` across the lists that contain it, with
the constant **k = 60**. A weighted fusion mode is also available: it min-max
normalises each list and combines them with weights **0.6 for vector and 0.4
for keyword**. RRF is the default because it is robust to incomparable score
scales.

## Candidate pool and result count

Each branch fetches a candidate pool of **40 chunks**, and the default number
of returned results is **8**. The pool is larger than the result count so that
fusion and reranking have enough material to reorder.

## Reranking

Reranking is optional. The lexical reranker rewards query-term coverage, exact
phrase presence, heading matches and earlier first hits, blended with the fused
score. An LLM reranker is available when a model is configured; it receives
numbered candidates and returns them ordered, and any malformed ordering falls
back to lexical order.

## Scoring transparency

Every result carries its fused score plus the vector similarity and keyword
rank that produced it, so the search UI can show why a passage matched.
