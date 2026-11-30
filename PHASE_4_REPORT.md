# Cortex AI — Phase 4 Report: Knowledge Graph

Phase 4 turns the flat entity index from Phase 1–3 into a source-grounded
knowledge graph: eleven node kinds, eight relationship types, per-occurrence
provenance, confirmed-vs-inferred separation, human corrections that survive
re-ingestion, permission-safe queries and an interactive explorer. Numbers in
this report come from `backend/scripts/run_phase4_eval.py`; the raw output is
`backend/evals/results/phase4_eval.json` (run 2026-11-26T05:45:30Z).

## Outcome

| Gate | Target | Measured | Status |
|---|---|---|---|
| Node precision / recall (labelled corpus) | — | 1.000 / 1.000 (28/28) | pass |
| Confirmed relationship precision | ≥ 0.80 | 1.000 (18/18) | pass |
| Confirmed relationship recall | ≥ 0.80 | 1.000 (18/18) | pass |
| Typed edges with source evidence | 1.0 | 1.000 (21/21) | pass |
| Evidence quote contains both endpoints | — | 0.952 (20/21) | recorded |
| Duplicate nodes | 0 | 0.000 | pass |
| Restricted nodes leaked to a member | 0 | 0 | pass |
| Overview latency (28 nodes) | — | p50 6.0 ms, p95 14.1 ms | pass |
| Overview latency (400 nodes / 1 200 edges) | < 3 s | test asserts, passes in CI run | pass |
| Backend test suite | all green | 62 passed (20 new graph tests) | pass |

The single quote mismatch is the alias case: the sentence says
“postgres uses Redis”, while the entity’s display name is `PostgreSQL`. The
evidence quote is correct; the strict string check only knows the display name.

## Graph model

`backend/app/models.py` defines the canonical vocabulary (`NODE_KINDS`,
`RELATIONS`):

- **Nodes** — `project`, `document`, `technology`, `language`, `library`,
  `api`, `function`, `class`, `research_concept`, `named_entity`, `topic`.
- **Relations** — `uses_technology`, `depends_on`, `references`, `implements`,
  `related_to`, `derived_from`, `discusses`, `contradicts`.

Every document becomes a `document` node (`entities.document_id`), and states
`discusses` edges to the entities found in its chunks. Technologies,
languages, libraries, projects and named entities come from a curated
vocabulary plus symbol/API/ticket extraction; topics exist only after a human
approves them.

`entities` carries `aliases`, `description`, `origin` (`extracted` / `manual`),
`confidence`, `is_approved`, `document_id` and `merged_into_id`. `edges` carries
`origin`, `confidence`, `evidence_count`, `created_by` and the latest
`evidence_chunk_id`. A new `edge_evidence` table stores one row per occurrence
with the verbatim sentence (`quote`), character offsets and the chunk — so an
edge never exists without text behind it. `suppressed_edges` remembers human
deletions and `graph_corrections` is the audit trail. Migration
`0004_graph_phase4` adds all of it and backfills provenance for pre-existing
edges.

## Extraction

`backend/app/services/entities.py` is deterministic and testable:

- **Entity extraction** — vocabulary terms (longest-match, overlap-safe),
  functions (`parse_document()`), CamelCase classes, HTTP endpoints
  (`GET /api/v1/documents`), ticket ids (`INC-2041`) and conservative multi-word
  proper nouns (sentence-start stoplist; no duplicate when the first word is
  already a vocabulary term).
- **Relationship extraction** — sentence segmentation with offsets; adjacent
  entity mentions are linked by a cue phrase between them (`uses`, `depends on`,
  `built with`, `derived from`, `contradicts`, `implements`, `references`,
  `discusses`, `related to`). Reversed cues (`is used by`, `is required by`)
  flip direction. No cue means the pair becomes an **inferred** `related_to` at
  0.35 confidence instead of a claim; `implements` pointing at a language is
  downgraded to inference because “implements code parsing for TypeScript” is
  not a claim about TypeScript.
- **Guarantees** — confirmed edges carry confidence 0.75–0.9 and at least one
  evidence row; inferred edges are explicitly labelled and can be filtered out
  in the API and UI.

## Permissions

`backend/app/services/graph.py` applies `accessible_document_ids` at SQL level
to every read path: overview nodes, edges, expansion, search, statistics,
entity detail and edge detail. An entity is visible only if it has a chunk in
an accessible document, is a document node of an accessible document, or is an
approved topic. An ingested edge is visible only if one of its evidence chunks
is accessible (manual edges are visible because their creator is recorded).
Evidence quotes are filtered the same way, so a restricted document cannot leak
through a shared entity’s detail panel.

## Corrections

All mutations are workspace-scoped, audited in `graph_corrections` and exposed
in the UI:

- **Merge duplicate nodes** (`POST /graph/entities/{id}/merge`) — moves chunk
  links, aliases and mentions; rewrites edges to the target, merges duplicate
  edges with their evidence and drops the resulting self-loops.
- **Delete a relationship** (`DELETE /graph/edges/{id}`) — removes the edge and
  records a suppression keyed by `(src, dst, relation)` so re-indexing cannot
  bring it back.
- **Edit a relationship** (`PATCH /graph/edges/{id}`) — relation, confidence or
  origin (e.g. mark inferred as confirmed); uniqueness conflicts return `409`.
- **Edit a node** (`PATCH /graph/entities/{id}`) — rename, re-kind, describe or
  add aliases; name collisions return `409`.
- **Approve topics** (`POST /graph/topics`, `POST /graph/entities/{id}/approve-topic`)
  — creates an approved topic node, optionally linked to the source concept with
  a manual, confirmed `related_to` edge.

## API

Documented in `API_CONTRACTS.md`: `GET /graph` (name filter, node kinds,
relations, origin, minimum confidence, node limit), `GET /graph/search`,
`GET /graph/stats`, `GET /graph/corrections`, `GET /graph/entities/{id}`,
`GET /graph/entities/{id}/expand`, `GET /graph/edges/{id}`, plus the mutation
endpoints above. Reads are permission-scoped; all listed payloads include
`origin`, `confidence` and evidence.

## Visualization

`frontend/app/(console)/graph/page.tsx` is a React Flow explorer:

- zoom/pan, drag and fit-view; deterministic radial layout by node kind with
  collision avoidance;
- node search with a result dropdown that focuses the node and opens its detail
  panel (loading neighbours when the node is outside the current view);
- filters for kind, relationship, confirmed/inferred and minimum confidence,
  plus a node limit;
- graph statistics (nodes/edges, confirmed vs inferred, distributions by kind
  and relation, average degree, top entities) and the recent-corrections log;
- relationship details with per-occurrence quotes, document title, page/heading/
  chunk location, confidence and a link to the source document;
- node expansion (button and double click), merge-into-target, topic approval,
  mark-confirmed and delete-with-reason.

Verified in the built-in browser at 390 px and 1280 px with a logged-in account:
the explorer renders, a node opens its detail panel, a relationship opens its
evidence, and the mobile layout stacks without horizontal overflow.

## Tests

`backend/tests/test_graph_phase4.py` (11 API-level tests) and
`backend/tests/test_graph_extraction.py` (9 unit tests) cover:

- typed nodes and confirmed provenance (quote, offsets, document, location);
- every indexed edge having evidence or a manual creator;
- search, kind/relation/origin filters and statistics;
- node expansion and edge details;
- duplicate merging with alias preservation, and no surviving duplicates;
- conflicting names across kinds and idempotent topic approval (`409` on a
  same-kind rename collision);
- relationship deletion, audit entry and survival across re-indexing;
- permission isolation for nodes, edges and evidence, and visibility after a
  space grant;
- a 400-node / 1 200-edge graph: overview capped at the limit, nodes/edges
  consistent, queries under 3 s;
- correction validation and `404` for unknown edges;
- document deletion removing its graph node;
- extraction polarity, reversed cues, inference limits, determinism and
  vocabulary/proper-noun deduplication.

## Limitations

- Extraction is rule-based, not an LLM. It is precise on explicit sentences and
  deliberately conservative: a relationship stated across two entities with a
  third in between becomes inference, and implicit relations are not guessed.
- Named-entity recall is limited to ticket ids and multiword proper nouns; free
  text named entities are not attempted.
- Inferred edges describe co-occurrence only. They are labelled in the API and
  UI and are excluded from confirmed-relation precision.
- The explorer caps a request at 400 nodes and 3 000 edges; expansion is
  incremental. Very large workspaces need paged exploration rather than one
  canvas.
- Merge is manual by design: the system surfaces duplicates and conflicts but
  never merges without a human decision.
