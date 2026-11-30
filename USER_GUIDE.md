# User Guide

Cortex AI answers questions from your own documents and shows where every
answer came from. This guide walks through the console; the API is documented in
`API_REFERENCE.md`.

## Sign in

Open `http://localhost:3000`. Create an account (or use the one you were
given) and sign in. The session is kept in an httpOnly cookie; "Sign out" in the
sidebar revokes it on the server.

## Dashboard

Counters for indexed documents, chunks, graph entities and research runs, plus
recent activity. Use it to confirm ingestion finished after an upload.

## Documents

1. **Upload** — choose a file (Markdown, text, PDF, DOCX, code, and the formats
   listed on the page). Give it a title and a space.
2. **Attach to a space** so search and chat can see it.
3. Watch the status: `processing` → `ready`, or `failed` with an error you can
   read in the document's audit panel.
4. **Reindex** re-runs extraction without re-uploading.
5. **Delete** removes the file, its chunks, embeddings, graph edges and cached
   answers. Deletion propagates; nothing is left behind.

A duplicate upload (identical bytes) is refused with the existing document, so
you never index the same file twice.

## Search

Type a query and pick spaces. Results show the matching passage with the terms
highlighted, the document and page/section, and a score.

- **Mode** — hybrid (default) mixes keyword and semantic; keyword is exact;
  vector is paraphrase-oriented.
- **Filters** narrow by space, source, type or date.
- **Query expansion** adds synonyms when the first pass is thin.
- **Rerank** reorders the top results for relevance.

You only ever see documents you are allowed to read.

## Chat

Ask a question in plain language. The answer cites the passages it used; open a
citation to jump to the source. If the corpus does not contain the answer, the
assistant says so instead of guessing. Conversations are saved; delete one from
the conversation list.

## Knowledge graph

A map of what the corpus is about: projects, documents, technologies,
languages, libraries, APIs, functions, classes, research concepts, named
entities and topics you approved.

- **Search** a node, **expand** its neighbourhood.
- Every edge carries evidence (the document and the sentence it came from).
- **Correct** a label or relation, **merge** duplicates, **reject** wrong edges,
  and **approve a topic** to promote it into the vocabulary.

## Research

1. Create a project, state the question, choose spaces/sources and a depth.
2. Start the run. It plans, gathers evidence, compares sources, surfaces
   contradictions and gaps, then synthesizes.
3. Watch findings arrive; **pause**, **resume** or **cancel** at any time.
4. The evidence explorer lists each finding with its source; the report is built
   from that evidence, so every claim keeps a citation.
5. Export the report as Markdown.

## Memory

Long-lived facts Cortex keeps about your work: explicit facts you state, project
context, conversation summaries, research outcomes and procedures.

- **Search** or browse by category.
- When a new fact contradicts an old one, you get a **conflict** to resolve or
  dismiss — nothing is silently overwritten.
- Every record keeps **version history**; **export** gives you all of it as JSON.

## Sync

Point a sync source at a folder or repository and run a sync. Changes are
detected per item (added, modified, deleted) and only the deltas are
re-ingested. Use it for notes kept in a git repository.

## GitHub

Connect an account with a token (stored encrypted). Approve individual
repositories before they are indexed — nothing is read until you approve it.
Approved repositories are chunked by symbol (file, class, function with real
line ranges) so code answers point at exact lines. Revoking a repository
deletes its indexed code.

## Settings

- **Models** — the active embedding and generation model and the current mode
  (LLM or extractive).
- **Members and access** — workspace membership, space grants, source grants.
  A private space and a restricted source are visible only to users holding a
  grant for them; the workspace owner holds both implicitly.
- **Service tokens** — create a token for another system (the secret is shown
  once), choose scopes, rotate or revoke. Every call through the external API is
  logged.

## Tips

- Put related material in one space; hybrid search fuses better over a coherent
  corpus.
- Prefer Markdown and text for exact answers; PDFs are page-cited, which is
  still precise but coarser.
- If an answer looks thin, check that the document is `ready` and attached to the
  space you searched.
