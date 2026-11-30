"""Citation validation and answer auditing.

Rules enforced here:
- a marker is only valid if it points at a passage that was actually in the
  context handed to the model;
- every factual sentence must carry at least one valid marker, otherwise it is
  reported as an unsupported claim;
- a citation is "supported" when the sentence citing it shares enough content
  terms with that passage (deterministic check, no model needed).
"""

import re
from dataclasses import dataclass, field

from app.services.query import STOPWORDS

_MARKER_RE = re.compile(r"\[(\d{1,3}(?:\s*[,;]\s*\d{1,3})*)\]")
_WORD_RE = re.compile(r"[A-Za-z0-9_]{2,}")
_ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "vs.", "fig.", "no.", "al.", "dr.", "mr.", "ms.")
_CITATION_HINT = re.compile(r"\[[^\]]+\]|https?://|^\s*[-*+]\s|^\s*\d+\.\s")
_LEADING_MARKERS_RE = re.compile(r"^(?:\s*\[\d{1,3}(?:\s*[,;]\s*\d{1,3})*\])+\s*")


@dataclass
class CitationAudit:
    valid_markers: list[int] = field(default_factory=list)
    invalid_markers: list[int] = field(default_factory=list)
    claims_total: int = 0
    claims_cited: int = 0
    claims_supported: int = 0
    unsupported_rate: float = 0.0
    support_rate: float = 1.0
    unsupported_sentences: list[str] = field(default_factory=list)
    weak_citations: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "valid_markers": self.valid_markers,
            "invalid_markers": self.invalid_markers,
            "claims_total": self.claims_total,
            "claims_cited": self.claims_cited,
            "claims_supported": self.claims_supported,
            "unsupported_rate": round(self.unsupported_rate, 4),
            "support_rate": round(self.support_rate, 4),
            "unsupported_sentences": self.unsupported_sentences,
            "weak_citations": self.weak_citations,
        }


def extract_markers(text: str) -> list[int]:
    markers: list[int] = []
    for match in _MARKER_RE.finditer(text or ""):
        for part in re.split(r"[,;]", match.group(1)):
            part = part.strip()
            if part.isdigit():
                markers.append(int(part))
    return markers


def strip_invalid_markers(text: str, evidence_count: int) -> tuple[str, list[int]]:
    """Remove markers that point outside the evidence set, keep the prose."""
    invalid: list[int] = []

    def replace(match: re.Match) -> str:
        numbers = [int(p) for p in re.split(r"[,;]", match.group(1)) if p.strip().isdigit()]
        kept = [n for n in numbers if 1 <= n <= evidence_count]
        invalid.extend(n for n in numbers if not 1 <= n <= evidence_count)
        if not kept:
            return ""
        return "[" + ", ".join(str(n) for n in sorted(dict.fromkeys(kept))) + "]"

    cleaned = _MARKER_RE.sub(replace, text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([.,;:!?])", r"\1", cleaned)
    return cleaned, invalid


def used_citations(citations: list[dict], text: str) -> list[dict]:
    """Keep only the passages the answer actually cites."""
    markers = set(extract_markers(text))
    return [c for c in citations if c.get("marker") in markers]


def split_sentences(text: str) -> list[str]:
    """Split prose into sentences while keeping list items and code intact."""
    sentences: list[str] = []
    buffer = ""
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped:
            if buffer.strip():
                sentences.append(buffer.strip())
            buffer = ""
            continue
        if stripped.startswith(("#", "```", "|")):
            if buffer.strip():
                sentences.append(buffer.strip())
            buffer = ""
            sentences.append(stripped)
            continue
        buffer = f"{buffer} {stripped}".strip()
        start = 0
        for match in re.finditer(r"[.!?]+[\"')\]]?\s+", buffer):
            sentence = buffer[start : match.end()].strip()
            lowered = sentence.lower()
            if any(lowered.rstrip().endswith(abbr) for abbr in _ABBREVIATIONS):
                continue
            if sentences and not _WORD_RE.search(sentence):
                sentences[-1] = f"{sentences[-1]} {sentence}"
            else:
                sentences.append(sentence)
            start = match.end()
        buffer = buffer[start:]
    if buffer.strip():
        sentences.append(buffer.strip())
    return _reattach_leading_markers(sentences)


def _reattach_leading_markers(sentences: list[str]) -> list[str]:
    """Move a marker that starts a fragment back onto the sentence it closes."""
    merged: list[str] = []
    for sentence in sentences:
        match = _LEADING_MARKERS_RE.match(sentence)
        if match and merged:
            merged[-1] = f"{merged[-1]} {match.group(0).strip()}"
            rest = sentence[match.end() :].strip()
            if rest:
                merged.append(rest)
            continue
        merged.append(sentence)
    return merged


def _terms(text: str) -> set[str]:
    return {w.lower() for w in _WORD_RE.findall(text) if w.lower() not in STOPWORDS and len(w) > 2}


_REFUSAL_RE = re.compile(
    r"\b(do(?:es)? not contain enough information|not enough information|"
    r"cannot (?:answer|determine)|no information (?:about|on)|"
    r"do(?:es)? not (?:know|have enough))\b",
    re.IGNORECASE,
)


def is_refusal(sentence: str) -> bool:
    return bool(_REFUSAL_RE.search(sentence or ""))


def _is_claim(sentence: str) -> bool:
    if sentence.startswith(("#", "```", "|")):
        return False
    if sentence.rstrip().endswith("?"):
        return False
    if is_refusal(sentence):
        return False
    terms = _terms(_MARKER_RE.sub("", sentence))
    return len(terms) >= 3


def audit_answer(answer: str, evidence: dict[int, str]) -> CitationAudit:
    """Audit an answer against the numbered evidence that produced it."""
    audit = CitationAudit()
    limit = max(evidence) if evidence else 0
    audit.valid_markers = sorted({m for m in extract_markers(answer) if 1 <= m <= limit})
    audit.invalid_markers = sorted({m for m in extract_markers(answer) if m < 1 or m > limit})

    for sentence in split_sentences(answer):
        if not _is_claim(sentence):
            continue
        markers = [m for m in extract_markers(sentence) if 1 <= m <= limit]
        audit.claims_total += 1
        if not markers:
            audit.unsupported_sentences.append(sentence[:240])
            continue
        audit.claims_cited += 1
        sentence_terms = _terms(_MARKER_RE.sub("", sentence))
        cited_terms: set[str] = set()
        for marker in markers:
            cited_terms |= _terms(evidence.get(marker, ""))
        overlap = len(sentence_terms & cited_terms) / max(1, len(sentence_terms))
        if overlap >= 0.25 or len(sentence_terms) <= 3:
            audit.claims_supported += 1
        else:
            audit.weak_citations.append(sentence[:240])

    if audit.claims_total:
        audit.unsupported_rate = 1 - audit.claims_cited / audit.claims_total
        audit.support_rate = audit.claims_supported / audit.claims_total
    else:
        audit.unsupported_rate = 0.0
        audit.support_rate = 1.0
    return audit


def has_citationation_hint(sentence: str) -> bool:
    return bool(_CITATION_HINT.search(sentence))
