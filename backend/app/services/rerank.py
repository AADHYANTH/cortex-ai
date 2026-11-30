"""Reranking of retrieved candidates.

``lexical`` is deterministic and always available: it rewards query-term
coverage, exact phrase presence, heading matches and earlier first hits, and
blends that with the fused retrieval score.

``llm`` is optional and used only when a model is configured: the top
candidates are listed to the model, which returns their ids ordered by
usefulness. The response is validated (permutation of known ids only); on any
failure the lexical order is kept and the trace records why.
"""

from dataclasses import dataclass

from app.services.llm import LLMError, complete, parse_json_object
from app.services.model_config import LLMConfig
from app.services.query import STOPWORDS

_WORD_RE = __import__("re").compile(r"[A-Za-z0-9_]{2,}")


def _terms(text: str) -> set[str]:
    return {
        w.lower() for w in _WORD_RE.findall(text or "") if w.lower() not in STOPWORDS and len(w) > 2
    }


@dataclass
class RerankOutcome:
    results: list
    method: str
    note: str = ""


def lexical_rerank(query: str, candidates: list, top_k: int | None = None) -> RerankOutcome:
    if not candidates:
        return RerankOutcome([], "lexical")
    query_terms = _terms(query)
    phrase = " ".join(query.lower().split())
    base_scores = [float(getattr(c, "score", 0.0)) for c in candidates]
    low, high = min(base_scores), max(base_scores)
    span = (high - low) or 1.0

    def features(candidate) -> tuple[float, float]:
        content = getattr(candidate, "content", "") or ""
        heading = getattr(candidate, "heading_path", "") or ""
        content_terms = _terms(content)
        heading_terms = _terms(heading)
        coverage = len(query_terms & content_terms) / max(1, len(query_terms))
        heading_bonus = len(query_terms & heading_terms) / max(1, len(query_terms))
        phrase_bonus = 1.0 if phrase and phrase in content.lower() else 0.0
        normalized = (float(getattr(candidate, "score", 0.0)) - low) / span
        rank = 0.5 * normalized + 0.3 * coverage + 0.12 * heading_bonus + 0.08 * phrase_bonus
        return rank, coverage

    scored = []
    for candidate in candidates:
        rank, coverage = features(candidate)
        candidate.rerank_score = round(rank, 6)
        scored.append((rank, coverage, candidate))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    results = [c for _, _, c in scored]
    if top_k:
        results = results[:top_k]
    return RerankOutcome(results, "lexical")


async def llm_rerank(config: LLMConfig, query: str, candidates: list, top_k: int) -> RerankOutcome:
    if len(candidates) <= 2:
        return RerankOutcome(candidates, "llm", "too few candidates to rerank")
    listing = "\n\n".join(
        f"[{i}] {getattr(c, 'document_title', '')} › {getattr(c, 'heading_path', '')}\n"
        f"{(getattr(c, 'content', '') or '')[:400]}"
        for i, c in enumerate(candidates, start=1)
    )
    messages = [
        {
            "role": "system",
            "content": (
                "You rank retrieval candidates for a question. Return JSON only: "
                '{"order": [candidate numbers, most useful first]}. '
                "Only include numbers you were given. Rank by how directly the passage "
                "answers the question, not by length."
            ),
        },
        {"role": "user", "content": f"Question: {query}\n\nCandidates:\n{listing}"},
    ]
    try:
        response = await complete(config, messages, json_mode=True, max_tokens=200)
        order = parse_json_object(response.content).get("order") or []
        clean: list[int] = []
        for item in order:
            try:
                number = int(item)
            except (TypeError, ValueError):
                continue
            if 1 <= number <= len(candidates) and number not in clean:
                clean.append(number)
        if len(clean) < min(3, len(candidates)):
            raise LLMError("reranker returned too few valid ids")
        ordered = [candidates[n - 1] for n in clean]
        ordered += [c for i, c in enumerate(candidates, start=1) if i not in clean]
        return RerankOutcome(ordered[:top_k], "llm")
    except (LLMError, KeyError, TypeError) as exc:
        fallback = lexical_rerank(query, candidates, top_k)
        fallback.note = f"llm rerank failed ({type(exc).__name__}); lexical order kept"
        return fallback
