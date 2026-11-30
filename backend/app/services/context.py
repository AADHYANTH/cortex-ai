"""Context assembly and evidence sufficiency.

Retrieved chunks are turned into a numbered, budgeted evidence list. Assembly
expands neighbours of the strongest hits (so a passage split across chunks is
answerable), drops near-duplicates and caps how much one document can dominate.
If the evidence does not cover the question, the bundle is marked insufficient
and no model call is made.
"""

import re
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Chunk
from app.services.chunking import approx_tokens
from app.services.permissions import accessible_document_ids
from app.services.query import QueryPlan, content_terms
from app.services.retrieval import RetrievedChunk

_WORD_RE = re.compile(r"[A-Za-z0-9_]{2,}")


@dataclass
class EvidencePassage:
    marker: int
    result: RetrievedChunk
    content: str

    @property
    def location(self) -> str:
        return self.result.location


@dataclass
class ContextBundle:
    passages: list[EvidencePassage] = field(default_factory=list)
    sufficient: bool = False
    reason: str = ""
    coverage: float = 0.0
    top_score: float = 0.0
    dropped: int = 0
    neighbours: int = 0
    tokens: int = 0

    @property
    def evidence_map(self) -> dict[int, str]:
        return {p.marker: p.content for p in self.passages}

    def prompt_block(self) -> str:
        parts = []
        for passage in self.passages:
            citation = passage.result
            location_bits = []
            if citation.heading_path:
                location_bits.append(citation.heading_path)
            if citation.page_from:
                page = f"p. {citation.page_from}"
                if citation.page_to and citation.page_to != citation.page_from:
                    page += f"-{citation.page_to}"
                location_bits.append(page)
            if citation.line_from:
                lines = f"L{citation.line_from}"
                if citation.line_to and citation.line_to != citation.line_from:
                    lines += f"-{citation.line_to}"
                location_bits.append(lines)
            where = " › ".join(location_bits) if location_bits else f"chunk {citation.ordinal + 1}"
            parts.append(
                f"[{passage.marker}] {citation.document_title} — {where}\n{passage.content}"
            )
        return "\n\n".join(parts)

    def citations(self) -> list[dict]:
        from app.services.retrieval import citation_payload

        return [citation_payload(p.result, p.marker) for p in self.passages]


def _jaccard(a: str, b: str) -> float:
    left = {w.lower() for w in _WORD_RE.findall(a)}
    right = {w.lower() for w in _WORD_RE.findall(b)}
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _term_coverage(plan: QueryPlan, text: str) -> float:
    terms = [t for t in content_terms(plan.search_text) if len(t) > 2]
    if not terms:
        return 0.0
    haystack = text.lower()
    return sum(1 for term in terms if term in haystack) / len(terms)


async def _neighbours(
    session: AsyncSession,
    user_id: UUID,
    workspace_id: UUID,
    result: RetrievedChunk,
    budget_left: int,
) -> list[RetrievedChunk]:
    rows = (
        (
            await session.execute(
                select(Chunk)
                .where(
                    Chunk.document_id == result.document_id,
                    Chunk.ordinal.in_([result.ordinal - 1, result.ordinal + 1]),
                    Chunk.document_id.in_(accessible_document_ids(user_id, workspace_id)),
                )
                .order_by(Chunk.ordinal)
            )
        )
        .scalars()
        .all()
    )
    neighbours: list[RetrievedChunk] = []
    for chunk in rows:
        if approx_tokens(chunk.content) > budget_left:
            continue
        neighbours.append(
            RetrievedChunk(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                document_title=result.document_title,
                mime_type=result.mime_type,
                ordinal=chunk.ordinal,
                content=chunk.content,
                heading_path=chunk.heading_path,
                page_from=chunk.page_from,
                page_to=chunk.page_to,
                line_from=chunk.line_from,
                line_to=chunk.line_to,
                score=result.score * 0.9,
                vector_score=result.vector_score,
                keyword_score=result.keyword_score,
                space_id=result.space_id,
                space_name=result.space_name,
                source_id=result.source_id,
                source_name=result.source_name,
                matched_by=["neighbour"],
                snippet=chunk.content[:320],
            )
        )
    return neighbours


async def assemble(
    session: AsyncSession,
    *,
    user_id: UUID,
    workspace_id: UUID,
    plan: QueryPlan,
    results: list[RetrievedChunk],
    budget_tokens: int | None = None,
    allow_neighbours: bool = True,
) -> ContextBundle:
    settings = get_settings()
    budget = budget_tokens or settings.rag_context_tokens
    bundle = ContextBundle()
    if not results:
        bundle.reason = "no passages were retrieved"
        return bundle

    bundle.top_score = max(r.score for r in results)
    per_document: dict = {}
    seen_contents: list[str] = []
    used_tokens = 0
    marker = 0
    accepted: list[RetrievedChunk] = []

    def try_add(result: RetrievedChunk, *, is_neighbour: bool = False) -> bool:
        nonlocal used_tokens, marker
        if per_document.get(result.document_id, 0) >= (3 if is_neighbour else 2):
            bundle.dropped += 1
            return False
        if any(_jaccard(result.content, other) > 0.9 for other in seen_contents):
            bundle.dropped += 1
            return False
        cost = approx_tokens(result.content) + 30
        if used_tokens + cost > budget:
            bundle.dropped += 1
            return False
        marker += 1
        bundle.passages.append(
            EvidencePassage(marker=marker, result=result, content=result.content)
        )
        seen_contents.append(result.content)
        per_document[result.document_id] = per_document.get(result.document_id, 0) + 1
        used_tokens += cost
        return True

    for index, result in enumerate(results):
        if not try_add(result):
            continue
        accepted.append(result)
        # Expand neighbours for the strongest hits only, to add context without
        # flooding the budget with weak material.
        if allow_neighbours and index < 3 and result.score >= 0.45 * bundle.top_score:
            for neighbour in await _neighbours(
                session, user_id, workspace_id, result, budget - used_tokens
            ):
                if try_add(neighbour, is_neighbour=True):
                    bundle.neighbours += 1

    bundle.tokens = used_tokens
    joined = "\n".join(p.content for p in bundle.passages)
    bundle.coverage = round(_term_coverage(plan, joined), 4)
    best_vector = max((r.vector_score or 0.0) for r in results)
    best_keyword = max((r.keyword_score or 0.0) for r in results)

    if not bundle.passages:
        bundle.sufficient = False
        bundle.reason = "context budget could not fit any passage"
        return bundle
    if bundle.coverage < settings.rag_min_coverage:
        bundle.sufficient = False
        bundle.reason = (
            f"retrieved evidence covers only {bundle.coverage:.0%} of the question terms"
        )
        return bundle
    if (
        best_vector < settings.rag_min_vector_similarity
        and best_keyword < settings.rag_min_keyword_score
    ):
        bundle.sufficient = False
        bundle.reason = "best retrieval score is too weak to answer from"
        return bundle

    bundle.sufficient = True
    return bundle
