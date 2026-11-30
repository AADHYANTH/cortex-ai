"""Deterministic text helpers for evidence, contradictions and citations."""

from __future__ import annotations

import re

_WORD_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9_+.#-]*")
_NUMBER_RE = re.compile(
    r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*(ms|s|sec|seconds?|mb|gb|kb|%|x|times|users?|rps|qps)?", re.I
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])|(?<=[.!?])\n+")

STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "been",
    "but",
    "by",
    "can",
    "could",
    "did",
    "do",
    "does",
    "for",
    "from",
    "had",
    "has",
    "have",
    "how",
    "if",
    "in",
    "into",
    "is",
    "it",
    "its",
    "may",
    "more",
    "most",
    "no",
    "not",
    "of",
    "on",
    "or",
    "our",
    "out",
    "should",
    "so",
    "such",
    "than",
    "that",
    "the",
    "their",
    "them",
    "then",
    "there",
    "these",
    "they",
    "this",
    "those",
    "to",
    "under",
    "up",
    "use",
    "used",
    "using",
    "was",
    "we",
    "were",
    "what",
    "when",
    "where",
    "which",
    "while",
    "who",
    "will",
    "with",
    "would",
    "you",
}

NEGATIONS = {
    "not",
    "no",
    "never",
    "none",
    "cannot",
    "can't",
    "doesn't",
    "don't",
    "isn't",
    "aren't",
    "without",
    "fails",
    "failed",
    "unable",
    "lacks",
    "lack",
}

_HEDGES = {"may", "might", "could", "sometimes", "often", "generally", "typically"}


def sentences(text: str) -> list[str]:
    """Split prose into sentences without losing punctuation."""
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    if not cleaned:
        return []
    parts = [p.strip() for p in _SENTENCE_SPLIT.split(cleaned) if p.strip()]
    if len(parts) == 1 and len(cleaned) > 320:
        parts = _windows(cleaned, 300)
    return parts


def _windows(text: str, size: int) -> list[str]:
    words = text.split()
    out: list[str] = []
    for start in range(0, len(words), size // 6 or 40):
        piece = " ".join(words[start : start + 60]).strip()
        if piece:
            out.append(piece)
        if start + 60 >= len(words):
            break
    return out


def content_tokens(text: str) -> list[str]:
    tokens = [t.lower() for t in _WORD_RE.findall(text or "")]
    return [t for t in tokens if len(t) > 2 and t not in STOPWORDS]


def overlap(a: str, b: str) -> float:
    """Jaccard-like containment: shared content words over the smaller set."""
    left = set(content_tokens(a))
    right = set(content_tokens(b))
    if not left or not right:
        return 0.0
    return round(len(left & right) / min(len(left), len(right)), 4)


def has_negation(text: str) -> bool:
    tokens = {t.lower() for t in _WORD_RE.findall(text or "")}
    normalized = (text or "").lower()
    return bool(tokens & NEGATIONS) or bool(
        re.search(r"\b(does not|do not|is not|are not|cannot|will not)\b", normalized)
    )


def numbers(text: str) -> list[tuple[float, str]]:
    found: list[tuple[float, str]] = []
    for match in _NUMBER_RE.finditer(text or ""):
        try:
            value = float(match.group(1).replace(",", ""))
        except ValueError:
            continue
        unit = (match.group(2) or "").lower()
        found.append((value, unit))
    return found


def best_sentence(quote_source: str, query: str, *, min_len: int = 36, max_len: int = 480) -> str:
    """Pick the sentence that best answers ``query`` (deterministic)."""
    options = [s for s in sentences(quote_source) if len(s) >= min_len] or sentences(quote_source)
    if not options:
        return (quote_source or "").strip()[:max_len]
    scored = sorted(
        options,
        key=lambda s: (overlap(s, query), -abs(len(s) - 180)),
        reverse=True,
    )
    best = scored[0]
    if len(best) > max_len:
        best = best[: max_len - 1].rsplit(" ", 1)[0] + "…"
    return best.strip()


def short(text: str, limit: int = 240) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def keywords(text: str, limit: int = 6) -> list[str]:
    seen: list[str] = []
    for token in content_tokens(text):
        if token not in seen:
            seen.append(token)
        if len(seen) >= limit:
            break
    return seen


__all__ = [
    "STOPWORDS",
    "best_sentence",
    "content_tokens",
    "has_negation",
    "keywords",
    "numbers",
    "overlap",
    "sentences",
    "short",
]
