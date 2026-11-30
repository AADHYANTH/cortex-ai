"""Query understanding: normalisation, intent, expansion and filter hints.

The plan is deterministic and offline by default. When a model is configured,
the caller may replace ``search_text`` with a history-aware rewrite produced by
the model (see :mod:`app.services.rag`); expansions are still computed here and
recorded in the trace.
"""

import re
from dataclasses import dataclass, field

_WORD_RE = re.compile(r"[A-Za-z0-9_+#.-]{2,}")
_SPACE_RE = re.compile(r"\s+")
_FOLLOWUP_START = re.compile(
    r"^(and|but|so|then|also|what about|how about|why|how|which|who|where|when|"
    r"does it|do they|is it|are they|can it|explain that|tell me more)\b",
    re.IGNORECASE,
)
_FOLLOWUP_PRONOUN = re.compile(
    r"\b(it|its|they|them|their|this|that|these|those|he|she)\b", re.IGNORECASE
)

STOPWORDS = {
    "the",
    "a",
    "an",
    "and",
    "or",
    "of",
    "to",
    "in",
    "on",
    "for",
    "with",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "being",
    "this",
    "that",
    "these",
    "those",
    "it",
    "its",
    "as",
    "at",
    "by",
    "from",
    "do",
    "does",
    "did",
    "how",
    "what",
    "why",
    "when",
    "where",
    "which",
    "who",
    "whom",
    "can",
    "could",
    "should",
    "would",
    "will",
    "shall",
    "may",
    "might",
    "must",
    "i",
    "we",
    "you",
    "they",
    "he",
    "she",
    "them",
    "their",
    "our",
    "your",
    "my",
    "me",
    "us",
    "there",
    "here",
    "about",
    "into",
    "over",
    "under",
    "than",
    "then",
    "also",
    "very",
    "much",
    "many",
    "more",
    "most",
    "some",
    "any",
    "all",
    "each",
    "such",
    "not",
    "no",
    "yes",
    "if",
    "but",
    "so",
    "because",
    "while",
    "between",
}

# Domain and abbreviation expansions. Keys are matched case-insensitively as
# whole words; values are added to the keyword branch (never to the vector query
# alone, so semantic recall is not distorted by a wrong synonym).
SYNONYMS: dict[str, list[str]] = {
    "rrf": ["reciprocal rank fusion", "fusion"],
    "fts": ["full text search", "full-text"],
    "bm25": ["keyword ranking", "full text"],
    "rag": ["retrieval augmented generation", "retrieval"],
    "llm": ["language model", "model"],
    "ocr": ["optical character recognition", "scanned"],
    "jwt": ["json web token", "token", "session"],
    "auth": ["authentication", "authorization", "login"],
    "authn": ["authentication"],
    "authz": ["authorization"],
    "api": ["endpoint", "route"],
    "db": ["database", "postgres"],
    "pg": ["postgresql", "postgres"],
    "vec": ["vector", "embedding"],
    "vector": ["embedding", "semantic"],
    "embedding": ["vector", "semantic"],
    "semantic": ["embedding", "vector"],
    "dedup": ["deduplication", "duplicate"],
    "dedupe": ["deduplication", "duplicate"],
    "k8s": ["kubernetes"],
    "ci": ["continuous integration", "pipeline"],
    "cd": ["continuous delivery", "deployment"],
    "p95": ["percentile", "latency"],
    "latency": ["p95", "response time"],
    "throughput": ["requests per second", "qps"],
    "chunk": ["chunks", "passage", "segment"],
    "chunks": ["chunk", "passage"],
    "citation": ["citations", "source", "reference"],
    "citations": ["citation", "sources"],
    "hallucination": ["unsupported", "invented"],
    "permission": ["access control", "authorization"],
    "permissions": ["access control", "grants"],
    "schema": ["table", "database schema"],
    "migration": ["alembic", "schema change"],
    "backup": ["snapshot", "restore"],
    "failover": ["replica", "replication"],
    "rate": ["rate limit", "throttle"],
    "timeout": ["timed out", "latency"],
    "idempotent": ["idempotency", "retry"],
    "stream": ["streaming", "sse"],
    "streaming": ["stream", "sse"],
    "rerank": ["re-ranking", "ranking"],
    "expansion": ["synonym", "query expansion"],
}

INTENT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("definition", re.compile(r"\b(what is|what are|define|meaning of|stands for)\b", re.I)),
    (
        "howto",
        re.compile(r"\b(how do|how does|how to|steps|configure|set up|setup|install)\b", re.I),
    ),
    ("why", re.compile(r"\b(why|reason|rationale|because)\b", re.I)),
    (
        "comparison",
        re.compile(r"\b(compare|difference|versus|vs\.?|better than|trade-?off)\b", re.I),
    ),
    (
        "list",
        re.compile(r"\b(list|enumerate|which ones|what are the .*(options|steps|fields))\b", re.I),
    ),
    ("yesno", re.compile(r"^(is|are|does|do|can|should|will|did)\b", re.I)),
    (
        "lookup",
        re.compile(
            r"\b(value|how many|number of|default|config value|which file|where is)\b", re.I
        ),
    ),
]

MIME_HINTS = {
    "pdf": "application/pdf",
    "markdown": "text/markdown",
    "md": "text/markdown",
    "code": "text/x-python",
    "python": "text/x-python",
    "csv": "text/csv",
    "json": "application/json",
    "html": "text/html",
}


@dataclass
class QueryPlan:
    original: str
    search_text: str
    intent: str = "lookup"
    expansions: list[str] = field(default_factory=list)
    terms: list[str] = field(default_factory=list)
    followup: bool = False
    rewrite: str | None = None
    filter_hints: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "original": self.original,
            "search_text": self.search_text,
            "intent": self.intent,
            "expansions": self.expansions,
            "terms": self.terms,
            "followup": self.followup,
            "rewrite": self.rewrite,
            "filter_hints": self.filter_hints,
        }


def normalize(text: str) -> str:
    return _SPACE_RE.sub(" ", (text or "").strip())


def words(text: str) -> list[str]:
    return [w.lower() for w in _WORD_RE.findall(text or "")]


def content_terms(text: str) -> list[str]:
    seen: dict[str, None] = {}
    for word in words(text):
        token = word.strip(".-_")
        if len(token) < 2 or token in STOPWORDS or token.isdigit():
            continue
        seen.setdefault(token, None)
    return list(seen)


def detect_intent(text: str) -> str:
    for name, pattern in INTENT_PATTERNS:
        if pattern.search(text):
            return name
    return "lookup"


def is_followup(text: str) -> bool:
    stripped = normalize(text)
    if not stripped:
        return False
    return bool(_FOLLOWUP_START.match(stripped)) or (
        len(content_terms(stripped)) <= 3 and bool(_FOLLOWUP_PRONOUN.search(stripped))
    )


def expand_terms(text: str) -> list[str]:
    """Return extra keyword terms for the plan (synonyms and acronym expansions)."""
    expanded: list[str] = []
    lowered = f" {text.lower()} "
    for key, values in SYNONYMS.items():
        if re.search(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", lowered):
            for value in values:
                if value not in expanded:
                    expanded.append(value)
    return expanded


def extract_filter_hints(text: str) -> dict:
    hints: dict = {}
    lowered = text.lower()
    for word, mime in MIME_HINTS.items():
        if re.search(rf"\b{word}\b", lowered):
            hints.setdefault("mime_types", []).append(mime)
    if re.search(r"\bspring|last week|recent(ly)?\b", lowered):
        hints["recency"] = "fresh"
    return hints


def build_plan(text: str, *, history: list[dict] | None = None, expanded: bool = True) -> QueryPlan:
    original = normalize(text)
    followup = is_followup(original) and bool(history)
    expansion = expand_terms(original) if expanded else []
    terms = content_terms(original)
    search_text = original
    rewrite: str | None = None
    if followup:
        # Heuristic standalone query for retrieval when no model rewrite is
        # available: prepend the previous user question's content terms.
        previous = next(
            (m.get("content", "") for m in reversed(history or []) if m.get("role") == "user"),
            "",
        )
        if previous:
            rewrite = f"{previous} {original}".strip()
            search_text = normalize(f"{previous} {original}")
    return QueryPlan(
        original=original,
        search_text=search_text,
        intent=detect_intent(original),
        expansions=expansion,
        terms=terms,
        followup=followup,
        rewrite=rewrite,
        filter_hints=extract_filter_hints(original),
    )


def keyword_query_terms(plan: QueryPlan) -> list[str]:
    """Terms for the OR-expanded keyword branch, quoted for tsquery safety."""
    base = plan.terms + [t for expansion in plan.expansions for t in content_terms(expansion)]
    seen: dict[str, None] = {}
    for term in base:
        term = re.sub(r"[^a-z0-9_]", "", term)
        if len(term) >= 2:
            seen.setdefault(term, None)
    return list(seen)
