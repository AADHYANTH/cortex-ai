"""Deterministic, source-grounded entity and relationship extraction.

Every node and edge produced here points back at the sentence that stated it.
Two evidence strengths are distinguished:

* ``confirmed`` — an explicit cue in the sentence ("uses", "depends on", ...).
* ``inferred`` — the entities merely co-occur in the same sentence; the edge is
  stored as ``related_to`` with low confidence and is labelled as inferred.

The vocabulary is curated so extraction is reproducible and testable; a later
LLM extractor can emit the same structures without changing the storage model.
"""

import re
from dataclasses import dataclass

NODE_KINDS = (
    "project",
    "document",
    "technology",
    "language",
    "library",
    "api",
    "function",
    "class",
    "research_concept",
    "named_entity",
    "topic",
)

RELATIONS = (
    "uses_technology",
    "depends_on",
    "references",
    "implements",
    "related_to",
    "derived_from",
    "discusses",
    "contradicts",
)

# key (lowercase match) -> (display name, canonical kind)
TECH_VOCAB: dict[str, tuple[str, str]] = {
    "python": ("Python", "language"),
    "typescript": ("TypeScript", "language"),
    "javascript": ("JavaScript", "language"),
    "sql": ("SQL", "language"),
    "react": ("React", "technology"),
    "next.js": ("Next.js", "technology"),
    "nextjs": ("Next.js", "technology"),
    "fastapi": ("FastAPI", "technology"),
    "flask": ("Flask", "technology"),
    "django": ("Django", "technology"),
    "sqlalchemy": ("SQLAlchemy", "library"),
    "alembic": ("Alembic", "library"),
    "pydantic": ("Pydantic", "library"),
    "postgresql": ("PostgreSQL", "technology"),
    "postgres": ("PostgreSQL", "technology"),
    "pgvector": ("pgvector", "library"),
    "redis": ("Redis", "technology"),
    "sqlite": ("SQLite", "technology"),
    "docker": ("Docker", "technology"),
    "docker compose": ("Docker Compose", "technology"),
    "kubernetes": ("Kubernetes", "technology"),
    "github actions": ("GitHub Actions", "technology"),
    "github": ("GitHub", "technology"),
    "git": ("Git", "technology"),
    "jwt": ("JWT", "technology"),
    "oauth": ("OAuth", "technology"),
    "oauth2": ("OAuth 2.0", "technology"),
    "authentication": ("Authentication", "technology"),
    "authorization": ("Authorization", "technology"),
    "rbac": ("RBAC", "technology"),
    "rag": ("RAG", "research_concept"),
    "retrieval": ("Retrieval", "research_concept"),
    "embeddings": ("Embeddings", "research_concept"),
    "embedding": ("Embeddings", "research_concept"),
    "llm": ("LLM", "research_concept"),
    "langgraph": ("LangGraph", "technology"),
    "langfuse": ("Langfuse", "technology"),
    "pymupdf": ("PyMuPDF", "library"),
    "tree-sitter": ("Tree-sitter", "library"),
    "tailwind": ("Tailwind CSS", "technology"),
    "shadcn/ui": ("shadcn/ui", "technology"),
    "react flow": ("React Flow", "library"),
    "cytoscape": ("Cytoscape.js", "library"),
    "openai": ("OpenAI", "named_entity"),
    "cortex": ("Cortex AI", "project"),
    "jarvis": ("Jarvis OS", "project"),
    "devforge": ("DevForge AI", "project"),
    "hnsw": ("HNSW", "research_concept"),
    "full-text search": ("Full-text search", "research_concept"),
    "hybrid search": ("Hybrid search", "research_concept"),
    "knowledge graph": ("Knowledge graph", "research_concept"),
    "citations": ("Citations", "research_concept"),
    "audit log": ("Audit log", "research_concept"),
    "multi-tenancy": ("Multi-tenancy", "research_concept"),
    "rate limit": ("Rate limiting", "research_concept"),
    "rate limiting": ("Rate limiting", "research_concept"),
}

_SORTED_TERMS = sorted(TECH_VOCAB, key=len, reverse=True)
_FUNC_RE = re.compile(r"(?<![\w.])([a-z_][a-z0-9_]{3,})\(\)")
_CLASS_RE = re.compile(r"\b([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+)\b")
_API_RE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[A-Za-z0-9_\-./{}:]+)")
_TICKET_RE = re.compile(r"\b([A-Z]{2,5}-\d{1,6})\b")
_PROPER_RE = re.compile(r"\b([A-Z][a-z]{2,}(?:\s+(?:[A-Z][a-z]{2,}|[A-Z]{2,}|[0-9]{2,})){1,3})\b")
_SENTENCE_RE = re.compile(r"[^.!?\n]+(?:[.!?]+|$)")

# Words that usually start a sentence rather than a proper noun.
_PROPER_STOPWORDS = {
    "a",
    "all",
    "also",
    "an",
    "and",
    "answer",
    "answers",
    "any",
    "as",
    "at",
    "because",
    "before",
    "both",
    "but",
    "by",
    "chunk",
    "chunks",
    "confidence",
    "create",
    "delete",
    "document",
    "documents",
    "each",
    "edge",
    "edges",
    "evidence",
    "every",
    "for",
    "from",
    "generated",
    "if",
    "in",
    "indexed",
    "it",
    "its",
    "node",
    "nodes",
    "no",
    "not",
    "note",
    "of",
    "on",
    "only",
    "or",
    "query",
    "request",
    "response",
    "result",
    "results",
    "return",
    "returns",
    "search",
    "see",
    "since",
    "source",
    "sources",
    "stores",
    "that",
    "the",
    "then",
    "these",
    "this",
    "those",
    "to",
    "update",
    "uploaded",
    "use",
    "user",
    "users",
    "using",
    "when",
    "while",
    "with",
    "without",
    "workspace",
    "workspaces",
    "yes",
}

# (relation, pattern, confidence, reversed) — checked in order, first match wins.
_CUES: list[tuple[str, re.Pattern[str], float, bool]] = [
    (
        "contradicts",
        re.compile(
            r"\b(?:contradicts?|conflicts? with|inconsistent with|supersedes?|"
            r"contradicted by|replaced by)\b"
        ),
        0.85,
        False,
    ),
    (
        "derived_from",
        re.compile(
            r"\b(?:derived from|based on|built from|generated from|forked from|inspired by)\b"
        ),
        0.85,
        False,
    ),
    (
        "depends_on",
        re.compile(r"\b(?:depends? on|required by|depended on by)\b"),
        0.88,
        False,
    ),
    (
        "implements",
        re.compile(r"\b(?:implements?|realizes?|exposes?|ships?)\b"),
        0.8,
        False,
    ),
    (
        "references",
        re.compile(
            r"\b(?:references?|refers? to|points? to|links? to|see also|cites?|documented in)\b"
        ),
        0.8,
        False,
    ),
    (
        "uses_technology",
        re.compile(
            r"\b(?:uses?|using|utilizes?|leverages?|relies on|built (?:with|on)|"
            r"powered by|used by|wraps?)\b"
        ),
        0.9,
        False,
    ),
    (
        "discusses",
        re.compile(
            r"\b(?:discusses?|describes?|covers?|explains?|documents?|mentions?|details?)\b"
        ),
        0.8,
        False,
    ),
    (
        "related_to",
        re.compile(
            r"\b(?:related to|associated with|works? with|integrates? with|connects? to|"
            r"alongside|together with|combined with|paired with)\b"
        ),
        0.75,
        False,
    ),
]

_REVERSED_CUES = re.compile(
    r"\b(?:used by|required by|depended on by|contradicted by|replaced by)\b"
)

INFERRED_SAME_SENTENCE = 0.35
MAX_RELATIONS_PER_CHUNK = 80


@dataclass(frozen=True)
class EntityMention:
    name: str
    normalized: str
    kind: str
    start: int
    end: int


@dataclass(frozen=True)
class RelationMention:
    src: EntityMention
    dst: EntityMention
    relation: str
    origin: str
    confidence: float
    quote: str
    char_start: int
    char_end: int


def _add(
    found: dict[str, EntityMention],
    match: re.Match[str] | None,
    name: str,
    kind: str,
    unique: bool = True,
) -> None:
    if match is None:
        return
    normalized = name.lower()
    key = f"{normalized}|{kind}|{match.start()}" if not unique else f"{normalized}|{kind}"
    if key in found:
        return
    found[key] = EntityMention(name, normalized, kind, match.start(), match.end())


def extract_mentions(text: str, limit: int = 240) -> list[EntityMention]:
    """Every mention of every entity, with offsets (one entry per occurrence)."""
    found: dict[str, EntityMention] = {}
    overlap: list[tuple[int, int]] = []

    for term in _SORTED_TERMS:
        pattern = re.compile(r"(?<![\w./-])" + re.escape(term) + r"(?![\w-])", re.IGNORECASE)
        per_term = 0
        for match in pattern.finditer(text):
            if any(start <= match.start() and match.end() <= end for start, end in overlap):
                continue
            display, kind = TECH_VOCAB[term]
            _add(found, match, display, kind, unique=False)
            overlap.append((match.start(), match.end()))
            per_term += 1
            if per_term >= 6:
                break

    for match in _FUNC_RE.finditer(text):
        if not match.group(1).startswith("_"):
            _add(found, match, f"{match.group(1)}()", "function", unique=False)

    for match in _CLASS_RE.finditer(text):
        if match.group(1).lower() not in TECH_VOCAB:
            _add(found, match, match.group(1), "class", unique=False)

    for match in _API_RE.finditer(text):
        path = match.group(2).rstrip(".,;:)")
        _add(found, match, f"{match.group(1).upper()} {path}", "api", unique=False)

    for match in _TICKET_RE.finditer(text):
        _add(found, match, match.group(1), "named_entity", unique=False)

    for match in _PROPER_RE.finditer(text):
        phrase = match.group(1)
        words = phrase.split()
        if words[0].lower() in _PROPER_STOPWORDS:
            continue
        if len(phrase) > 60:
            continue
        normalized = phrase.lower()
        if words[0].lower() in TECH_VOCAB or normalized in TECH_VOCAB:
            continue
        if any(mention.normalized == normalized for mention in found.values()):
            continue
        _add(found, match, phrase, "named_entity", unique=False)

    mentions = sorted(found.values(), key=lambda m: m.start)
    return mentions[:limit]


def extract_entities(text: str, limit: int = 80) -> list[EntityMention]:
    """Unique entities mentioned in ``text`` (first occurrence keeps the offset)."""
    unique: dict[str, EntityMention] = {}
    for mention in extract_mentions(text):
        unique.setdefault(f"{mention.normalized}|{mention.kind}", mention)
    return list(unique.values())[:limit]


def _sentences(text: str):
    for match in _SENTENCE_RE.finditer(text):
        sentence = match.group(0)
        if len(sentence.strip()) < 4:
            continue
        yield match.start(), match.end(), sentence


def _find_cue(between: str) -> tuple[str, str, float, bool] | None:
    for relation, pattern, confidence, _ in _CUES:
        if pattern.search(between):
            reversed_ = bool(_REVERSED_CUES.search(between))
            return relation, "confirmed", confidence, reversed_
    return None


def extract_relations(
    text: str, mentions: list[EntityMention] | None = None
) -> list[RelationMention]:
    """Return typed relationships with the sentence that supports each one.

    A relationship is ``confirmed`` only when a cue phrase sits between the two
    mentions in the same sentence. Otherwise adjacent mentions are linked as an
    ``inferred`` ``related_to`` at low confidence — never as a factual claim.
    """
    mentions = mentions if mentions is not None else extract_mentions(text)
    if len(mentions) < 2:
        return []

    results: list[RelationMention] = []
    seen: set[tuple[str, str, str]] = set()

    for start, end, sentence in _sentences(text):
        inside = [m for m in mentions if m.start >= start and m.end <= end]
        if len(inside) < 2:
            continue
        inside.sort(key=lambda m: m.start)
        quote = " ".join(sentence.split())[:400]

        for first, second in zip(inside, inside[1:], strict=False):
            if first.normalized == second.normalized and first.kind == second.kind:
                continue
            between = text[first.end : second.start].lower()
            cue = _find_cue(between)
            if cue is None:
                src, dst = first, second
                relation, origin, confidence = (
                    "related_to",
                    "inferred",
                    INFERRED_SAME_SENTENCE,
                )
            else:
                relation, origin, confidence, reversed_ = cue
                src, dst = (second, first) if reversed_ else (first, second)
                if relation == "implements" and dst.kind in {
                    "language",
                    "named_entity",
                    "document",
                    "topic",
                }:
                    # "implements code parsing for TypeScript" is co-occurrence,
                    # not a claim that TypeScript is implemented.
                    relation, origin, confidence = (
                        "related_to",
                        "inferred",
                        INFERRED_SAME_SENTENCE,
                    )
            key = (src.normalized, dst.normalized, relation)
            if key in seen:
                continue
            seen.add(key)
            results.append(
                RelationMention(
                    src=src,
                    dst=dst,
                    relation=relation,
                    origin=origin,
                    confidence=confidence,
                    quote=quote,
                    char_start=start,
                    char_end=end,
                )
            )
            if len(results) >= MAX_RELATIONS_PER_CHUNK:
                return results
    return results
