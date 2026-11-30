"""The fourteen-stage research orchestrator.

State lives in the database (run cursor + one row per stage), so a run can be
paused, cancelled, resumed or recovered after a restart without losing the
work of stages that already succeeded. Each stage is a separate transaction.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import (
    REPORT_TEMPLATES,
    RESEARCH_STAGE_KEYS,
    Document,
    ResearchContradiction,
    ResearchEvent,
    ResearchEvidence,
    ResearchGap,
    ResearchReport,
    ResearchRun,
    ResearchStage,
)
from app.services.permissions import accessible_document_ids
from app.services.research.analysis import (
    assess_coverage,
    build_comparison,
    detect_contradictions,
    follow_up_retrieval,
    record_contradictions,
    record_gaps,
)
from app.services.research.citations import verify_report
from app.services.research.evidence import gather_evidence, load_evidence
from app.services.research.model import (
    PLANNER_SYSTEM,
    ResearchModel,
    deterministic_plan,
    dump_plan,
    planner_prompt,
)
from app.services.research.reports import (
    assign_markers,
    build_findings,
    build_report,
    render_markdown,
)
from app.services.research.schemas import ResearchPlan, as_research_mode
from app.services.research.text import short

STAGE_TITLES = {
    "plan": "Plan the research",
    "decompose": "Decompose into subquestions",
    "retrieve": "Retrieve evidence",
    "assess_evidence": "Evaluate evidence relevance",
    "coverage": "Assess subquestion coverage",
    "compare": "Build comparison matrix",
    "contradictions": "Detect contradictions",
    "gaps": "Identify gaps",
    "follow_up_retrieval": "Follow-up retrieval",
    "synthesize": "Synthesize findings",
    "draft_report": "Draft the report",
    "verify_citations": "Verify citations",
    "critique": "Critique and repair",
    "finalize": "Finalize",
    "export": "Prepare exports",
}

DEFAULT_DEPTH = 3
MAX_FOLLOW_UPS = 3
TERMINAL = {"completed", "failed", "cancelled"}


class ResearchEngine:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        model: ResearchModel | None = None,
    ):
        self.session_factory = session_factory
        self.model = model or ResearchModel()

    # -- public entry -------------------------------------------------------
    async def execute(self, run_id: UUID) -> None:
        """Run from the first unfinished stage until done, paused or cancelled."""
        while True:
            async with self.session_factory() as session:
                run = await session.get(ResearchRun, run_id)
                if run is None:
                    return
                if run.status == "paused":
                    return
                if run.status == "cancelled":
                    if run.finished_at is None:
                        run.finished_at = datetime.now(UTC)
                        await session.commit()
                    return
                if run.cursor >= len(RESEARCH_STAGE_KEYS):
                    run.status = "completed"
                    run.finished_at = datetime.now(UTC)
                    await emit_event(
                        session, run, "completed", "", "Research run completed.", run.stats
                    )
                    await session.commit()
                    return
                if run.status in {"queued", "failed"}:
                    run.status = "running"
                    run.error = None
                    run.finished_at = None
                    if run.started_at is None:
                        run.started_at = datetime.now(UTC)
                key = RESEARCH_STAGE_KEYS[run.cursor]
                stage = await _ensure_stage(session, run.id, key, run.cursor)
                stage.status = "running"
                stage.attempt += 1
                stage.started_at = datetime.now(UTC)
                stage.finished_at = None
                stage.error = None
                await emit_event(
                    session,
                    run,
                    "stage_started",
                    key,
                    f"{STAGE_TITLES.get(key, key)} started.",
                )
                await session.commit()

            async with self.session_factory() as session:
                run = await session.get(ResearchRun, run_id)
                if run is None:
                    return
                stage = (
                    await session.execute(
                        select(ResearchStage).where(
                            ResearchStage.run_id == run.id, ResearchStage.key == key
                        )
                    )
                ).scalar_one()
                project = await _project(session, run)
                started = time.monotonic()
                try:
                    output = await self._dispatch(session, run, project, key)
                    duration = int((time.monotonic() - started) * 1000)
                    skipped = bool(output.pop("_skipped", False))
                    stage.status = "skipped" if skipped else "completed"
                    stage.output = output
                    stage.duration_ms = duration
                    stage.finished_at = datetime.now(UTC)
                    run.cursor = stage.ordinal + 1
                    run.checkpoint = {
                        **(run.checkpoint or {}),
                        "last_stage": key,
                        "last_output": output,
                    }
                    if skipped:
                        reason = output.get("reason", "not required")
                        await emit_event(
                            session,
                            run,
                            "stage_skipped",
                            key,
                            f"{STAGE_TITLES.get(key, key)} skipped: {reason}.",
                        )
                    else:
                        await emit_event(
                            session,
                            run,
                            "stage_succeeded",
                            key,
                            f"{STAGE_TITLES.get(key, key)} finished in {duration} ms.",
                            {"duration_ms": duration},
                        )
                    await session.commit()
                except Exception as exc:  # stage failure is persisted, not lost
                    duration = int((time.monotonic() - started) * 1000)
                    stage.status = "failed"
                    stage.error = f"{type(exc).__name__}: {exc}"[:2000]
                    stage.duration_ms = duration
                    stage.finished_at = datetime.now(UTC)
                    run.status = "failed"
                    run.error = stage.error
                    run.finished_at = datetime.now(UTC)
                    await emit_event(
                        session,
                        run,
                        "stage_failed",
                        key,
                        f"{STAGE_TITLES.get(key, key)} failed: {stage.error}",
                    )
                    await session.commit()
                    return

    async def _dispatch(self, session, run, project, key: str) -> dict:
        handler = getattr(self, f"_stage_{key}")
        return await handler(session, run, project)

    # -- stages -------------------------------------------------------------
    async def _stage_plan(self, session, run, project) -> dict:
        titles = await self._accessible_titles(session, run)
        depth = int((project.options or {}).get("depth", DEFAULT_DEPTH))
        plan_obj: ResearchPlan | None = None
        repair = {"attempts": 0, "errors": [], "recovered": False}
        planner = "deterministic"
        model_name = ""
        if self.model.enabled:
            plan_obj, log, model_name = await self.model.json_validated(
                ResearchPlan,
                system=PLANNER_SYSTEM,
                user=planner_prompt(
                    project.question, project.mode, project.template, depth, titles
                ),
                max_tokens=1400,
            )
            repair = log.model_dump()
            if plan_obj is not None:
                planner = "llm"
        if plan_obj is None:
            plan = deterministic_plan(
                project.question,
                as_research_mode(project.mode),
                project.template,
                criteria=(project.options or {}).get("comparison_criteria"),
            )
        else:
            plan = plan_obj
        if plan.mode != project.mode:
            plan = plan.model_copy(update={"mode": as_research_mode(project.mode)})
        run.plan = dump_plan(plan)
        run.plan_version += 1
        return {
            "planner": planner,
            "model": model_name,
            "repair": repair,
            "plan": run.plan,
            "document_titles": len(titles),
        }

    async def _stage_decompose(self, session, run, project) -> dict:
        plan = run.plan or {}
        subquestions = []
        for item in plan.get("subquestions", []):
            queries = item.get("search_queries") or []
            if not queries:
                queries = [item.get("question", "")]
            subquestions.append(
                {
                    "question": item.get("question", ""),
                    "rationale": item.get("rationale", ""),
                    "search_queries": queries[:3],
                }
            )
        if len(subquestions) < 2:
            raise ValueError("plan produced too few subquestions")
        run.checkpoint = {**(run.checkpoint or {}), "subquestions": subquestions}
        return {
            "subquestions": subquestions,
            "count": len(subquestions),
            "comparison_criteria": plan.get("comparison_criteria", []),
            "comparison_entities": plan.get("comparison_entities", []),
        }

    async def _stage_retrieve(self, session, run, project) -> dict:
        subquestions = (run.checkpoint or {}).get("subquestions") or []
        depth = int((project.options or {}).get("depth", DEFAULT_DEPTH))
        result = await gather_evidence(
            session,
            run,
            user_id=run.requested_by,
            subquestions=subquestions,
            space_ids=list(project.space_ids or []),
            source_ids=list(project.source_ids or []),
            depth=depth,
        )
        return result

    async def _stage_assess_evidence(self, session, run, project) -> dict:
        evidence = await load_evidence(session, run.id)
        return {
            "evidence_total": len(evidence),
            "documents": len({str(item.document_id) for item in evidence if item.document_id}),
        }

    async def _stage_coverage(self, session, run, project) -> dict:
        subquestions = (run.checkpoint or {}).get("subquestions") or []
        evidence = await load_evidence(session, run.id)
        coverage = assess_coverage(subquestions, evidence)
        run.checkpoint = {**(run.checkpoint or {}), "coverage": coverage}
        return coverage

    async def _stage_compare(self, session, run, project) -> dict:
        if run.mode == "quick":
            return {"_skipped": True, "reason": "quick mode has no comparison matrix"}
        plan = run.plan or {}
        entities = plan.get("comparison_entities") or []
        criteria = plan.get("comparison_criteria") or ["approach", "trade-offs"]
        if not entities:
            return {"_skipped": True, "reason": "no comparable entities were identified"}
        evidence = await load_evidence(session, run.id)
        result = await build_comparison(
            session, run, entities=entities, criteria=criteria, evidence=evidence
        )
        run.checkpoint = {**(run.checkpoint or {}), "comparison": result}
        return result

    async def _stage_contradictions(self, session, run, project) -> dict:
        evidence = await load_evidence(session, run.id)
        found = detect_contradictions(evidence)
        count = await record_contradictions(session, run, found)
        run.checkpoint = {**(run.checkpoint or {}), "contradictions": count}
        return {
            "count": count,
            "kinds": sorted({item["kind"] for item in found}),
        }

    async def _stage_gaps(self, session, run, project) -> dict:
        coverage = (run.checkpoint or {}).get("coverage") or {}
        gaps = coverage.get("gaps") or []
        created = await record_gaps(session, run, gaps)
        return {"created": len(created), "questions": [g.question[:200] for g in created]}

    async def _stage_follow_up_retrieval(self, session, run, project) -> dict:
        open_gaps = list(
            (
                await session.execute(
                    select(ResearchGap)
                    .where(ResearchGap.run_id == run.id, ResearchGap.status == "open")
                    .order_by(ResearchGap.created_at)
                )
            )
            .scalars()
            .all()
        )
        if not open_gaps:
            return {"_skipped": True, "reason": "no open gaps to follow up"}
        depth = int((project.options or {}).get("depth", DEFAULT_DEPTH))
        result = await follow_up_retrieval(
            session,
            run,
            user_id=run.requested_by,
            gaps=open_gaps[:MAX_FOLLOW_UPS],
            space_ids=list(project.space_ids or []),
            source_ids=list(project.source_ids or []),
            depth=depth,
        )
        subquestions = (run.checkpoint or {}).get("subquestions") or []
        evidence = await load_evidence(session, run.id)
        coverage = assess_coverage(subquestions, evidence)
        run.checkpoint = {**(run.checkpoint or {}), "coverage": coverage}
        return result

    async def _stage_synthesize(self, session, run, project) -> dict:
        evidence = await load_evidence(session, run.id)
        markers, by_marker = assign_markers(evidence)
        findings = build_findings(run.plan or {}, evidence, markers)
        generated = 0
        if self.model.enabled:
            for finding in findings:
                if finding["insufficient"] or not finding["markers"]:
                    continue
                blocks = [
                    f"[{m}] {short(by_marker[m].quote, 400)}"
                    for m in finding["markers"]
                    if m in by_marker
                ]
                text, _ = await self.model.text(
                    system=(
                        "Answer the subquestion using ONLY the numbered evidence. "
                        "Cite every factual sentence with the matching marker like [3]. "
                        "If the evidence is insufficient, say so. Three sentences maximum."
                    ),
                    user=f"Subquestion: {finding['question']}\n\nEvidence:\n" + "\n".join(blocks),
                    max_tokens=320,
                )
                if text and any(f"[{m}]" in text for m in finding["markers"]):
                    finding["text"] = text.replace("\n", " ")
                    finding["model_generated"] = True
                    generated += 1
        run.checkpoint = {
            **(run.checkpoint or {}),
            "findings": findings,
            "markers": markers,
            "model_generated_findings": generated,
        }
        return {
            "findings": len(findings),
            "with_evidence": sum(1 for f in findings if not f["insufficient"]),
            "model_generated": generated,
        }

    async def _stage_draft_report(self, session, run, project) -> dict:
        checkpoint = run.checkpoint or {}
        evidence = await load_evidence(session, run.id)
        markers, by_marker = _rebuild_markers(checkpoint.get("markers"), evidence)
        findings = checkpoint.get("findings") or build_findings(run.plan or {}, evidence, markers)
        comparison = checkpoint.get("comparison")
        contradictions = [
            {
                "topic": row.topic,
                "kind": row.kind,
                "statement_a": row.statement_a,
                "statement_b": row.statement_b,
            }
            for row in (
                await session.execute(
                    select(ResearchContradiction).where(ResearchContradiction.run_id == run.id)
                )
            )
            .scalars()
            .all()
        ]
        gaps = await _gaps_payload(session, run.id)
        coverage = checkpoint.get("coverage") or {}
        template = run.template if run.template in REPORT_TEMPLATES else "technical_report"
        title = project.title.strip() or short(project.question, 90)
        report_data = build_report(
            template=template,
            title=title,
            plan=run.plan or {},
            findings=findings,
            comparison=comparison,
            contradictions=contradictions,
            gaps=gaps,
            by_marker=by_marker,
            coverage=coverage,
        )
        report = (
            await session.execute(
                select(ResearchReport).where(
                    ResearchReport.run_id == run.id, ResearchReport.template == template
                )
            )
        ).scalar_one_or_none()
        if report is None:
            report = ResearchReport(run_id=run.id, template=template, title=title)
            session.add(report)
        report.title = title
        report.sections = report_data["sections"]
        report.markdown = report_data["markdown"]
        report.word_count = report_data["word_count"]
        report.citation_audit = {}
        await session.flush()
        run.checkpoint = {
            **checkpoint,
            "report_id": str(report.id),
            "markers": markers,
            "template": template,
        }
        return {
            "template": template,
            "sections": [section["title"] for section in report_data["sections"]],
            "word_count": report_data["word_count"],
            "report_id": str(report.id),
        }

    async def _stage_verify_citations(self, session, run, project) -> dict:
        report = await _report(session, run)
        if report is None:
            raise ValueError("no report to verify")
        evidence = await load_evidence(session, run.id)
        _, by_marker = _rebuild_markers((run.checkpoint or {}).get("markers"), evidence)
        audit = await verify_report(session, run, report, by_marker=by_marker)
        report.word_count = len(report.markdown.split())
        run.checkpoint = {**(run.checkpoint or {}), "citation_audit": audit}
        return audit

    async def _stage_critique(self, session, run, project) -> dict:
        if run.mode != "deep":
            return {"_skipped": True, "reason": "critique runs only in deep mode"}
        report = await _report(session, run)
        if report is None:
            raise ValueError("no report to critique")
        audit = report.citation_audit or {}
        unsupported = audit.get("unsupported_claims") or []
        coverage = (run.checkpoint or {}).get("coverage") or {}
        notes: list[str] = []
        if unsupported:
            notes.append(
                f"{len(unsupported)} claim(s) lack full lexical support in their cited passage "
                "and should be re-checked before use."
            )
        open_gaps = [g for g in await _gaps_payload(session, run.id) if g.get("status") == "open"]
        if open_gaps:
            notes.append(f"{len(open_gaps)} question(s) remain unanswered by the corpus.")
        if coverage.get("coverage_ratio", 0) < 1:
            notes.append("Coverage below 100%; conclusions are limited to covered subquestions.")
        repaired = False
        if notes:
            sections = list(report.sections)
            limitations = next((s for s in sections if s.get("kind") == "limitations"), None)
            existing = limitations.get("bullets", []) if limitations else []
            if limitations is None:
                sections.append(
                    {
                        "title": "Review notes",
                        "kind": "limitations",
                        "paragraphs": ["Produced by the deep-mode critique stage."],
                        "bullets": notes,
                    }
                )
            else:
                limitations["bullets"] = [*existing, *notes]
            report.sections = sections
            report.markdown = render_markdown(report.title, sections)
            repaired = True
        return {
            "review_notes": notes,
            "repaired": repaired,
            "unsupported_claims": len(unsupported),
            "open_gaps": len(open_gaps),
        }

    async def _stage_finalize(self, session, run, project) -> dict:
        coverage = (run.checkpoint or {}).get("coverage") or {}
        evidence_count = (
            await session.execute(
                select(func.count(ResearchEvidence.id)).where(ResearchEvidence.run_id == run.id)
            )
        ).scalar_one()
        documents = (
            await session.execute(
                select(func.count(func.distinct(ResearchEvidence.document_id))).where(
                    ResearchEvidence.run_id == run.id
                )
            )
        ).scalar_one()
        gaps = await _gaps_payload(session, run.id)
        contradictions = (
            await session.execute(
                select(func.count(ResearchContradiction.id)).where(
                    ResearchContradiction.run_id == run.id
                )
            )
        ).scalar_one()
        report = await _report(session, run)
        stats = {
            "evidence": int(evidence_count),
            "documents": int(documents),
            "subquestions": len(coverage.get("per_subquestion", [])),
            "coverage_ratio": coverage.get("coverage_ratio", 0.0),
            "contradictions": int(contradictions),
            "open_gaps": sum(1 for gap in gaps if gap.get("status") == "open"),
            "report_words": report.word_count if report else 0,
            "duration_ms": _duration_ms(run),
        }
        run.stats = stats
        return stats

    async def _stage_export(self, session, run, project) -> dict:
        report = await _report(session, run)
        if report is None:
            raise ValueError("no report to export")
        audit = report.citation_audit or {}
        formats = ["markdown", "docx", "pdf"]
        run.status = "completed"
        run.finished_at = datetime.now(UTC)
        run.stats = {**(run.stats or {}), "exports": formats}
        project.status = "completed"
        await emit_event(
            session,
            run,
            "report_ready",
            "export",
            f"Report ready: {report.title} ({report.word_count} words).",
            {
                "report_id": str(report.id),
                "template": report.template,
                "formats": formats,
                "citations_verified": audit.get("markers_valid", 0),
                "unsupported_claims": audit.get("claims_unsupported", 0),
            },
        )
        return {
            "formats": formats,
            "report_id": str(report.id),
            "citations_verified": audit.get("markers_valid", 0),
            "citations_missing": audit.get("markers_removed", []),
        }

    # -- helpers ------------------------------------------------------------
    async def _accessible_titles(self, session: AsyncSession, run: ResearchRun) -> list[str]:
        stmt = (
            select(Document.title)
            .where(
                Document.workspace_id == run.workspace_id,
                Document.id.in_(accessible_document_ids(run.requested_by, run.workspace_id)),
            )
            .order_by(Document.created_at.desc())
            .limit(40)
        )
        return [row[0] for row in (await session.execute(stmt)).all() if row[0]]


async def _ensure_stage(
    session: AsyncSession, run_id: UUID, key: str, ordinal: int
) -> ResearchStage:
    stage = (
        await session.execute(
            select(ResearchStage).where(ResearchStage.run_id == run_id, ResearchStage.key == key)
        )
    ).scalar_one_or_none()
    if stage is None:
        stage = ResearchStage(run_id=run_id, key=key, ordinal=ordinal, status="pending")
        session.add(stage)
        await session.flush()
    return stage


async def emit_event(
    session: AsyncSession,
    run: ResearchRun,
    type_: str,
    stage_key: str,
    message: str,
    data: dict | None = None,
) -> None:
    seq = (
        await session.execute(
            select(func.max(ResearchEvent.seq)).where(ResearchEvent.run_id == run.id)
        )
    ).scalar()
    session.add(
        ResearchEvent(
            run_id=run.id,
            seq=int(seq or 0) + 1,
            type=type_,
            stage_key=stage_key,
            message=message[:1000],
            data=data or {},
        )
    )
    await session.flush()


async def _project(session: AsyncSession, run: ResearchRun):
    from app.models import ResearchProject

    return await session.get(ResearchProject, run.project_id)


async def _report(session: AsyncSession, run: ResearchRun) -> ResearchReport | None:
    report_id = (run.checkpoint or {}).get("report_id")
    if report_id:
        report = await session.get(ResearchReport, UUID(report_id))
        if report is not None:
            return report
    return (
        (
            await session.execute(
                select(ResearchReport)
                .where(ResearchReport.run_id == run.id)
                .order_by(ResearchReport.created_at.desc())
            )
        )
        .scalars()
        .first()
    )


async def _gaps_payload(session: AsyncSession, run_id: UUID) -> list[dict]:
    rows = (
        (
            await session.execute(
                select(ResearchGap)
                .where(ResearchGap.run_id == run_id)
                .order_by(ResearchGap.created_at)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(row.id),
            "question": row.question,
            "kind": row.kind,
            "severity": row.severity,
            "status": row.status,
            "attempts": row.attempts,
            "resolution": row.resolution,
        }
        for row in rows
    ]


def _rebuild_markers(
    stored: dict | None, evidence: list[ResearchEvidence]
) -> tuple[dict[str, int], dict[int, ResearchEvidence]]:
    by_id = {str(item.id): marker for marker, item in enumerate(evidence, start=1)}
    if stored:
        by_id = {str(key): int(value) for key, value in stored.items()}
    by_marker = {marker: None for marker in by_id.values()}
    for item in evidence:
        marker = by_id.get(str(item.id))
        if marker is not None:
            by_marker[marker] = item
    return by_id, {k: v for k, v in by_marker.items() if v is not None}


def _duration_ms(run: ResearchRun) -> int:
    if not run.started_at:
        return 0
    end = run.finished_at or datetime.now(UTC)
    return int((end - run.started_at).total_seconds() * 1000)


__all__ = ["STAGE_TITLES", "ResearchEngine", "emit_event"]
