"""Deterministic analysis stages: coverage, comparison, contradictions, gaps."""

from __future__ import annotations

import re
from itertools import combinations
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ResearchComparison,
    ResearchContradiction,
    ResearchEvidence,
    ResearchGap,
    ResearchRun,
)
from app.services.research.evidence import gather_evidence, location_label
from app.services.research.text import (
    content_tokens,
    has_negation,
    keywords,
    numbers,
    overlap,
    short,
)

COVERAGE_THRESHOLD = 0.12
MIN_CITATION_OVERLAP = 0.1


def assess_coverage(
    subquestions: list[dict],
    evidence: list[ResearchEvidence],
    *,
    threshold: float = COVERAGE_THRESHOLD,
) -> dict:
    per_question: list[dict] = []
    gaps: list[dict] = []
    for question in subquestions:
        prompt = question.get("question", "")
        items = [e for e in evidence if e.subquestion == prompt[:500]]
        relevant = [e for e in items if overlap(e.quote, prompt) >= threshold]
        covered = bool(relevant)
        per_question.append(
            {
                "question": prompt,
                "evidence": len(items),
                "relevant": len(relevant),
                "covered": covered,
                "best_score": round(max((e.score for e in items), default=0.0), 4),
            }
        )
        if not covered:
            gaps.append(
                {
                    "question": prompt,
                    "kind": "uncovered_subquestion",
                    "severity": "high" if not items else "medium",
                }
            )
    if not evidence:
        gaps.append(
            {
                "question": "No accessible indexed document addresses the research question.",
                "kind": "empty_corpus",
                "severity": "high",
            }
        )
    total_relevant = sum(
        1
        for e in evidence
        if any(
            q["question"] == e.subquestion[:500] and overlap(e.quote, q["question"]) >= threshold
            for q in per_question
        )
    )
    return {
        "per_subquestion": per_question,
        "gaps": gaps,
        "evidence_total": len(evidence),
        "relevant_total": total_relevant,
        "coverage_ratio": round(
            sum(1 for q in per_question if q["covered"]) / max(len(per_question), 1), 4
        ),
    }


async def record_gaps(
    session: AsyncSession, run: ResearchRun, gaps: list[dict]
) -> list[ResearchGap]:
    existing = {
        g.question
        for g in (await session.execute(select(ResearchGap).where(ResearchGap.run_id == run.id)))
        .scalars()
        .all()
    }
    created: list[ResearchGap] = []
    for gap in gaps:
        if gap["question"] in existing:
            continue
        row = ResearchGap(
            run_id=run.id,
            question=gap["question"][:1000],
            kind=gap.get("kind", "uncovered_subquestion"),
            severity=gap.get("severity", "medium"),
        )
        session.add(row)
        created.append(row)
    await session.flush()
    return created


async def follow_up_retrieval(
    session: AsyncSession,
    run: ResearchRun,
    *,
    user_id: UUID,
    gaps: list[ResearchGap],
    space_ids: list[str],
    source_ids: list[str],
    depth: int,
) -> dict:
    """One bounded extra pass per open gap, then resolve or leave open."""
    resolved = 0
    attempted = 0
    details: list[dict] = []
    for gap in gaps:
        if gap.status != "open" or gap.attempts >= 1:
            continue
        gap.attempts += 1
        attempted += 1
        expanded = " ".join([gap.question[:200], *keywords(gap.question, 4), "details evidence"])
        result = await gather_evidence(
            session,
            run,
            user_id=user_id,
            subquestions=[{"question": gap.question[:400], "search_queries": [expanded]}],
            space_ids=space_ids,
            source_ids=source_ids,
            depth=max(depth, 4),
        )
        added = int(result.get("evidence_added") or 0)
        if added:
            gap.status = "resolved"
            gap.resolution = f"Follow-up retrieval found {added} additional passage(s)."
            resolved += 1
        else:
            gap.resolution = "Follow-up retrieval found no further accessible evidence."
        details.append({"question": gap.question[:200], "added": added, "resolved": bool(added)})
    await session.flush()
    return {"attempted": attempted, "resolved": resolved, "details": details}


async def build_comparison(
    session: AsyncSession,
    run: ResearchRun,
    *,
    entities: list[str],
    criteria: list[str],
    evidence: list[ResearchEvidence],
) -> dict:
    """Fill an entity x criterion matrix, each cell citing real evidence."""
    await session.execute(delete(ResearchComparison).where(ResearchComparison.run_id == run.id))
    matrix: list[dict] = []
    for entity in entities[:6]:
        for criterion in criteria[:6]:
            scored: list[tuple[float, ResearchEvidence]] = []
            for item in evidence:
                entity_score = overlap(item.quote + " " + item.document_title, entity)
                criterion_score = overlap(item.quote, criterion)
                if entity_score <= 0.0:
                    continue
                combined = round(0.45 * entity_score + 0.55 * criterion_score, 4)
                if combined >= 0.08:
                    scored.append((combined, item))
            scored.sort(key=lambda pair: pair[0], reverse=True)
            top = scored[:2]
            row = ResearchComparison(
                run_id=run.id,
                entity=entity[:300],
                entity_kind="",
                criterion=criterion[:240],
                value=short(top[0][1].quote, 260) if top else "",
                summary=(
                    f"{top[0][1].document_title} ({location_label(top[0][1])})" if top else ""
                ),
                confidence=top[0][0] if top else 0.0,
                evidence_ids=[str(item.id) for _, item in top],
            )
            session.add(row)
            matrix.append(
                {
                    "entity": row.entity,
                    "criterion": row.criterion,
                    "value": row.value,
                    "confidence": row.confidence,
                    "evidence_ids": row.evidence_ids,
                    "source": row.summary,
                }
            )
    await session.flush()
    return {
        "entities": entities[:6],
        "criteria": criteria[:6],
        "filled_cells": sum(1 for cell in matrix if cell["value"]),
        "cells": len(matrix),
        "matrix": matrix,
    }


_QUALIFIERS = {"only", "always", "never", "exclusively", "primarily", "mostly"}
_TEMPORAL = re.compile(r"\b(before|after|until|since|version|v\d+(?:\.\d+)*)\b", re.I)


def _topic(a: str, b: str) -> str:
    shared = [t for t in content_tokens(a) if t in set(content_tokens(b))]
    return " ".join(shared[:5]) or "general claims"


def detect_contradictions(evidence: list[ResearchEvidence], *, limit: int = 40) -> list[dict]:
    """Find disagreeing passages: numeric, negation, scope and temporal kinds."""
    found: list[dict] = []
    pairs = list(combinations(evidence[:80], 2))
    for a, b in pairs:
        if a.quote.strip().lower() == b.quote.strip().lower():
            continue
        sim = overlap(a.quote, b.quote)
        if sim < 0.28:
            continue
        kind = ""
        explanation = ""
        severity = "medium"
        nums_a = [(v, u) for v, u in numbers(a.quote) if u]
        nums_b = [(v, u) for v, u in numbers(b.quote) if u]
        if nums_a and nums_b and sim >= 0.35:
            shared_units = {u for _, u in nums_a} & {u for _, u in nums_b}
            differing = any(
                abs(va - vb) > max(0.5, 0.05 * max(va, vb))
                for va, ua in nums_a
                for vb, ub in nums_b
                if ua == ub
            )
            if shared_units and differing:
                kind = "numerical"
                explanation = "The passages report different measured values for the same topic."
                severity = "high"
        if not kind and sim >= 0.5 and has_negation(a.quote) != has_negation(b.quote):
            kind = "negation"
            explanation = "One passage affirms what the other negates."
            severity = "high"
        if not kind and sim >= 0.55:
            qual_a = {t for t in content_tokens(a.quote) if t in _QUALIFIERS}
            qual_b = {t for t in content_tokens(b.quote) if t in _QUALIFIERS}
            if qual_a != qual_b:
                kind = "scope"
                explanation = "One passage limits the claim's scope; the other does not."
        if not kind and sim >= 0.5:
            if bool(_TEMPORAL.search(a.quote)) != bool(_TEMPORAL.search(b.quote)):
                kind = "temporal"
                explanation = "One passage ties the claim to a time or version; the other does not."
        if not kind:
            continue
        found.append(
            {
                "topic": _topic(a.quote, b.quote)[:300],
                "kind": kind,
                "severity": severity,
                "statement_a": a.quote,
                "statement_b": b.quote,
                "evidence_a_id": a.id,
                "evidence_b_id": b.id,
                "explanation": explanation,
            }
        )
        if len(found) >= limit:
            break
    return found


async def record_contradictions(
    session: AsyncSession, run: ResearchRun, contradictions: list[dict]
) -> int:
    await session.execute(
        delete(ResearchContradiction).where(ResearchContradiction.run_id == run.id)
    )
    for item in contradictions:
        session.add(
            ResearchContradiction(
                run_id=run.id,
                topic=item["topic"],
                kind=item["kind"],
                severity=item["severity"],
                statement_a=item["statement_a"],
                statement_b=item["statement_b"],
                evidence_a_id=item["evidence_a_id"],
                evidence_b_id=item["evidence_b_id"],
                explanation=item["explanation"],
            )
        )
    await session.flush()
    return len(contradictions)


__all__ = [
    "COVERAGE_THRESHOLD",
    "assess_coverage",
    "build_comparison",
    "detect_contradictions",
    "follow_up_retrieval",
    "record_contradictions",
    "record_gaps",
]
