# RAG Pipeline and Citation Rules

The answer engine is evidence-first: retrieval runs before generation, and the
model may only restate what retrieval returned.

## Query understanding

Each question is normalised, classified by intent (definition, how-to, why,
comparison, list, yes/no, lookup), expanded with domain synonyms for the
keyword branch, and checked for whether it is a follow-up. Follow-ups are
rewritten into a standalone question using the last turns of the conversation.

## Context assembly

Retrieved chunks are assembled under a context budget of **2400 tokens**. The
strongest hits also pull in their neighbouring chunks (previous and next
ordinal) when budget remains, and near-duplicate chunks are dropped. At most
two chunks per document are kept for direct hits, three including neighbours.

## Evidence gate

Before any model call, the engine checks whether the evidence is sufficient.
The gate requires:

- query-term coverage of at least **34 percent** across the assembled passages;
- and either a vector similarity of at least **0.12** or a keyword score of at
  least **0.015**.

If the gate fails, the assistant replies exactly: "The indexed documents do not
contain enough information to answer this question." No model is called.

## Generation

The model receives numbered evidence with a header naming the document, the
heading path and, when available, page or line numbers. It must cite every
factual sentence with a marker such as `[2]`.

## Citation validation

After generation every marker is checked against the passages that were in the
context. Markers outside that range are removed. If no valid citation remains,
the model answer is discarded and replaced with a short extract from the best
passage, with a real citation attached. Answers are streamed to the client, and
a final validation event lets the interface replace text that failed citation
checks.

## Refusals

A refusal is a valid answer. The pipeline prefers an honest "not enough
information" over an unsupported claim, and the evaluation harness measures how
often the refusal is correct.
