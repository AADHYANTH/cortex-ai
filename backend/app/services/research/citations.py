"""Citation verification: existence is deterministic, support is measured."""

from __future__ import annotations

import re
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, ResearchCitationCheck, ResearchEvidence, ResearchReport, ResearchRun
from app.services.research.reports import MARKER_RE, render_markdown
from app.services.research.text import overlap, sentences, short

SUPPORTED = 0.30
PARTIAL = 0.15


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


async def _chunk_contents(
    session: AsyncSession, evidence: list[ResearchEvidence]
) -> dict[UUID, str]:
    ids = [e.chunk_id for e in evidence if e.chunk_id]
    if not ids:
        return {}
    rows = (await session.execute(select(Chunk.id, Chunk.content).where(Chunk.id.in_(ids)))).all()
    return {row[0]: row[1] or "" for row in rows}


def _support_label(score: float) -> str:
    if score >= SUPPORTED:
        return "supported"
    if score >= PARTIAL:
        return "partially_supported"
    return "unsupported"


async def verify_report(
    session: AsyncSession,
    run: ResearchRun,
    report: ResearchReport,
    *,
    by_marker: dict[int, ResearchEvidence],
) -> dict:
    """Check every marker, strip invalid ones and persist per-claim results."""
    contents = await _chunk_contents(session, list(by_marker.values()))
    checks: list[dict] = []
    claims_total = 0
    supported = partial = unsupported = 0
    removed: list[int] = []
    unsupported_claims: list[dict] = []
    cleaned_sections: list[dict] = []

    for section in report.sections:
        new_section = {**section}
        for field in ("paragraphs", "bullets"):
            cleaned_lines: list[str] = []
            for line in section.get(field, []):
                for sentence in _split_claims(line):
                    markers = [int(m) for m in MARKER_RE.findall(sentence)]
                    if not markers:
                        cleaned_lines.append(sentence)
                        continue
                    claims_total += 1
                    claim = MARKER_RE.sub("", sentence).strip()
                    valid_markers: list[int] = []
                    best_support = "unsupported"
                    for marker in markers:
                        evidence = by_marker.get(marker)
                        status, detail, score = _check_marker(evidence, contents, claim)
                        support = _support_label(score)
                        checks.append(
                            {
                                "marker": marker,
                                "claim": claim,
                                "evidence_id": evidence.id if evidence else None,
                                "status": status,
                                "semantic_support": support,
                                "overlap": score,
                                "detail": detail,
                            }
                        )
                        if status == "valid":
                            valid_markers.append(marker)
                            if _RANK[support] > _RANK[best_support]:
                                best_support = support
                        elif marker not in removed:
                            removed.append(marker)
                    if best_support == "supported":
                        supported += 1
                    elif best_support == "partially_supported":
                        partial += 1
                    else:
                        unsupported += 1
                        unsupported_claims.append({"claim": short(claim, 240), "markers": markers})
                    if valid_markers:
                        cleaned_lines.append(
                            MARKER_RE.sub("", sentence).strip()
                            + "".join(f"[{m}]" for m in valid_markers)
                        )
                    else:
                        cleaned_lines.append(MARKER_RE.sub("", sentence).strip())
            new_section[field] = [line for line in cleaned_lines if line]
        cleaned_sections.append(new_section)

    report.sections = cleaned_sections
    report.markdown = render_markdown(report.title, cleaned_sections)
    audit = {
        "markers_total": len({c["marker"] for c in checks}),
        "markers_valid": len({c["marker"] for c in checks if c["status"] == "valid"}),
        "markers_removed": sorted(set(removed)),
        "claims_total": claims_total,
        "claims_supported": supported,
        "claims_partially_supported": partial,
        "claims_unsupported": unsupported,
        "unsupported_claim_rate": round(unsupported / max(claims_total, 1), 4),
        "unsupported_claims": unsupported_claims[:20],
        "existence_check": "quote must occur verbatim in the retrieved chunk",
        "support_check": (
            f"content-word containment, supported >= {SUPPORTED}, partial >= {PARTIAL}"
        ),
    }
    report.citation_audit = audit

    await session.execute(
        delete(ResearchCitationCheck).where(ResearchCitationCheck.report_id == report.id)
    )
    for check in checks:
        session.add(
            ResearchCitationCheck(
                run_id=run.id,
                report_id=report.id,
                marker=check["marker"],
                claim=check["claim"],
                evidence_id=check["evidence_id"],
                status=check["status"],
                semantic_support=check["semantic_support"],
                overlap=check["overlap"],
                detail=check["detail"],
            )
        )
    await session.flush()
    return audit


_RANK = {"unsupported": 0, "partially_supported": 1, "supported": 2}


def _check_marker(
    evidence: ResearchEvidence | None,
    contents: dict[UUID, str],
    claim: str,
) -> tuple[str, str, float]:
    if evidence is None:
        return "missing", "marker does not match any evidence row", 0.0
    if not evidence.chunk_id:
        return "unverified", "source chunk no longer exists", 0.0
    content = contents.get(evidence.chunk_id)
    if content is None:
        return "unverified", "source chunk could not be loaded", 0.0
    if _normalise(evidence.quote) not in _normalise(content):
        return "missing", "quoted text does not occur in the source chunk", 0.0
    score = overlap(claim, evidence.quote + " " + evidence.heading_path)
    return "valid", "quote verified in source chunk", score


def _split_claims(line: str) -> list[str]:
    parts = sentences(line)
    return parts or ([line] if line.strip() else [])


__all__ = ["SUPPORTED", "PARTIAL", "verify_report"]
