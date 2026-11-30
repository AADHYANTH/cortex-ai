"""Evidence collection: retrieval scoped by permission, quoted with provenance."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ResearchEvidence, ResearchRun
from app.services.research.text import best_sentence, overlap, short
from app.services.retrieval import SearchFilters, search

MIN_QUOTE_CHARS = 24
MAX_EVIDENCE_PER_QUESTION = 6


async def gather_evidence(
    session: AsyncSession,
    run: ResearchRun,
    *,
    user_id: UUID,
    subquestions: list[dict],
    space_ids: list[str],
    source_ids: list[str],
    depth: int,
) -> dict:
    """Retrieve, quote and persist evidence for each subquestion.

    Retrieval applies the caller's permission scope in SQL, so another user's
    documents can never become evidence. Restricted sources are also excluded
    unless the project selected them explicitly, because research reports are
    exported and shared.
    """
    filters = SearchFilters(
        space_ids=_uuids(space_ids) or None,
        source_ids=_uuids(source_ids) or None,
        include_restricted_sources=False,
    )
    limit = max(3, min(depth * 2, 12))
    existing = await _existing_quotes(session, run.id)
    per_question: dict[int, int] = {}
    total = 0

    for index, question in enumerate(subquestions):
        prompt = question.get("question", "")
        queries = [q for q in question.get("search_queries") or [] if q.strip()] or [prompt]
        added = 0
        for query in queries[:2]:
            try:
                result = await search(
                    session,
                    run.workspace_id,
                    user_id,
                    query,
                    filters,
                    limit=limit,
                    mode="hybrid",
                )
            except Exception:  # retrieval must not abort the whole run
                continue
            for chunk in result.results:
                if added >= MAX_EVIDENCE_PER_QUESTION:
                    break
                quote = best_sentence(chunk.content, f"{prompt} {query}")
                if len(quote) < MIN_QUOTE_CHARS:
                    continue
                key = (chunk.chunk_id, quote.lower())
                if key in existing:
                    continue
                evidence = ResearchEvidence(
                    run_id=run.id,
                    subquestion=prompt[:500],
                    chunk_id=chunk.chunk_id,
                    document_id=chunk.document_id,
                    document_title=chunk.document_title or "Untitled",
                    heading_path=chunk.heading_path or "",
                    page_from=chunk.page_from,
                    page_to=chunk.page_to,
                    line_from=chunk.line_from,
                    line_to=chunk.line_to,
                    quote=quote,
                    snippet=chunk.snippet or short(chunk.content, 320),
                    score=float(chunk.score or 0.0),
                    retrieval_mode=result.mode or "hybrid",
                    retrieval_query=query[:1000],
                    space_id=chunk.space_id,
                    source_id=chunk.source_id,
                )
                session.add(evidence)
                existing.add(key)
                added += 1
                total += 1
        per_question[index] = added

    await session.flush()
    return {
        "evidence_added": total,
        "per_subquestion": [
            {"question": q.get("question", "")[:300], "evidence": per_question.get(i, 0)}
            for i, q in enumerate(subquestions)
        ],
        "permission_scope": {
            "space_ids": [str(s) for s in (space_ids or [])],
            "source_ids": [str(s) for s in (source_ids or [])],
        },
    }


async def _existing_quotes(session: AsyncSession, run_id: UUID) -> set[tuple]:
    rows = (
        await session.execute(
            select(ResearchEvidence.chunk_id, ResearchEvidence.quote).where(
                ResearchEvidence.run_id == run_id
            )
        )
    ).all()
    return {(row[0], (row[1] or "").lower()) for row in rows}


def _uuids(values: list[str] | None) -> list[UUID]:
    out: list[UUID] = []
    for value in values or []:
        try:
            out.append(UUID(str(value)))
        except (ValueError, TypeError):
            continue
    return out


def location_label(evidence: ResearchEvidence) -> str:
    if evidence.page_from:
        return f"p. {evidence.page_from}" + (
            f"-{evidence.page_to}"
            if evidence.page_to and evidence.page_to != evidence.page_from
            else ""
        )
    if evidence.line_from:
        return f"L{evidence.line_from}" + (f"-{evidence.line_to}" if evidence.line_to else "")
    return evidence.heading_path or "chunk"


def evidence_payload(evidence: ResearchEvidence, marker: int | None = None) -> dict:
    return {
        "id": str(evidence.id),
        "marker": marker,
        "subquestion": evidence.subquestion,
        "document_id": str(evidence.document_id) if evidence.document_id else None,
        "document_title": evidence.document_title,
        "heading_path": evidence.heading_path,
        "quote": evidence.quote,
        "snippet": evidence.snippet,
        "location": location_label(evidence),
        "page_from": evidence.page_from,
        "page_to": evidence.page_to,
        "line_from": evidence.line_from,
        "line_to": evidence.line_to,
        "score": round(evidence.score, 4),
        "retrieval_query": evidence.retrieval_query,
        "retrieval_mode": evidence.retrieval_mode,
    }


async def load_evidence(session: AsyncSession, run_id: UUID) -> list[ResearchEvidence]:
    return list(
        (
            await session.execute(
                select(ResearchEvidence)
                .where(ResearchEvidence.run_id == run_id)
                .order_by(ResearchEvidence.score.desc(), ResearchEvidence.created_at)
            )
        )
        .scalars()
        .all()
    )


__all__ = [
    "MAX_EVIDENCE_PER_QUESTION",
    "evidence_payload",
    "gather_evidence",
    "load_evidence",
    "location_label",
    "overlap",
]
