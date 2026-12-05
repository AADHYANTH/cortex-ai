"""Research intelligence API: projects, runs, evidence, reports and exports."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import aliased

from app.api.deps import AIBudget, CurrentUser, CurrentWorkspace, SessionDep
from app.models import (
    REPORT_TEMPLATES,
    RESEARCH_STAGE_KEYS,
    ResearchCitationCheck,
    ResearchComparison,
    ResearchContradiction,
    ResearchEvent,
    ResearchEvidence,
    ResearchGap,
    ResearchProject,
    ResearchReport,
    ResearchRun,
    ResearchStage,
)
from app.services.research.engine import emit_event
from app.services.research.evidence import evidence_payload
from app.services.research.reports import MARKER_RE
from app.services.research.runner import is_active, spawn

router = APIRouter(prefix="/research", tags=["research"])

Mode = Literal["quick", "comparative", "deep"]
TERMINAL = {"completed", "failed", "cancelled"}


class ProjectCreate(BaseModel):
    question: str = Field(min_length=10, max_length=4000)
    title: str = Field(default="", max_length=300)
    mode: Mode = "quick"
    template: str = "technical_report"
    space_ids: list[UUID] = Field(default_factory=list)
    source_ids: list[UUID] = Field(default_factory=list)
    depth: int = Field(default=3, ge=1, le=6)
    comparison_criteria: list[str] = Field(default_factory=list, max_length=8)


class ProjectPatch(BaseModel):
    question: str | None = Field(default=None, min_length=10, max_length=4000)
    title: str | None = Field(default=None, max_length=300)
    mode: Mode | None = None
    template: str | None = None
    space_ids: list[UUID] | None = None
    source_ids: list[UUID] | None = None
    depth: int | None = Field(default=None, ge=1, le=6)


class RunStart(BaseModel):
    template: str | None = None
    depth: int | None = Field(default=None, ge=1, le=6)


@router.get("/templates")
async def list_templates() -> dict:
    return {
        "templates": [
            {
                "key": key,
                "label": key.replace("_", " ").title(),
                "sections": _outline(key),
            }
            for key in REPORT_TEMPLATES
        ],
        "modes": [
            {"key": "quick", "label": "Quick dive", "description": "Fast, focused answer."},
            {
                "key": "comparative",
                "label": "Comparative analysis",
                "description": "Side-by-side matrix with criteria.",
            },
            {
                "key": "deep",
                "label": "Deep research",
                "description": "Broader planning, contradiction and gap review.",
            },
        ],
    }


@router.post("/projects", status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreate,
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    _budget: AIBudget,
) -> dict:
    template = _template(payload.template)
    project = ResearchProject(
        workspace_id=workspace.id,
        created_by=user.id,
        title=payload.title.strip() or payload.question.strip()[:120],
        question=payload.question.strip(),
        mode=payload.mode,
        template=template,
        space_ids=[str(s) for s in payload.space_ids],
        source_ids=[str(s) for s in payload.source_ids],
        options={
            "depth": payload.depth,
            "comparison_criteria": payload.comparison_criteria,
        },
        status="draft",
    )
    session.add(project)
    await session.commit()
    return _project_payload(project, None)


@router.get("/projects")
async def list_projects(
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    limit: int = Query(default=30, ge=1, le=100),
) -> dict:
    stmt = (
        select(ResearchProject)
        .where(
            ResearchProject.workspace_id == workspace.id,
            ResearchProject.deleted_at.is_(None),
            or_(ResearchProject.created_by == user.id, workspace.owner_id == user.id),
        )
        .order_by(ResearchProject.updated_at.desc())
        .limit(limit)
    )
    projects = list((await session.execute(stmt)).scalars().all())
    latest: dict[UUID, ResearchRun] = {}
    if projects:
        run = aliased(ResearchRun)
        rows = (
            (
                await session.execute(
                    select(run)
                    .where(run.project_id.in_([p.id for p in projects]))
                    .order_by(run.project_id, run.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        for item in rows:
            latest.setdefault(item.project_id, item)
    return {"projects": [_project_payload(p, latest.get(p.id)) for p in projects]}


@router.get("/projects/{project_id}")
async def get_project(
    project_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> dict:
    project = await _project(session, project_id, user, workspace)
    runs = list(
        (
            await session.execute(
                select(ResearchRun)
                .where(ResearchRun.project_id == project.id)
                .order_by(ResearchRun.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return {
        **_project_payload(project, runs[0] if runs else None),
        "runs": [_run_payload(run) for run in runs[:20]],
    }


@router.patch("/projects/{project_id}")
async def patch_project(
    project_id: UUID,
    payload: ProjectPatch,
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
) -> dict:
    project = await _project(session, project_id, user, workspace)
    if payload.question is not None:
        project.question = payload.question.strip()
        if not project.title:
            project.title = project.question[:120]
    if payload.title is not None:
        project.title = payload.title.strip() or project.question[:120]
    if payload.mode is not None:
        project.mode = payload.mode
    if payload.template is not None:
        project.template = _template(payload.template)
    if payload.space_ids is not None:
        project.space_ids = [str(s) for s in payload.space_ids]
    if payload.source_ids is not None:
        project.source_ids = [str(s) for s in payload.source_ids]
    if payload.depth is not None:
        project.options = {**(project.options or {}), "depth": payload.depth}
    await session.commit()
    return _project_payload(project, None)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> Response:
    project = await _project(session, project_id, user, workspace)
    project.deleted_at = datetime.now(UTC)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/projects/{project_id}/runs", status_code=status.HTTP_202_ACCEPTED)
async def start_run(
    project_id: UUID,
    payload: RunStart,
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    _budget: AIBudget,
) -> dict:
    project = await _project(session, project_id, user, workspace)
    template = _template(payload.template or project.template)
    options = dict(project.options or {})
    if payload.depth is not None:
        options["depth"] = payload.depth
        project.options = options
    run = ResearchRun(
        project_id=project.id,
        workspace_id=workspace.id,
        requested_by=user.id,
        mode=project.mode,
        template=template,
        status="queued",
        plan={},
        checkpoint={},
        stats={},
        stage_count=len(RESEARCH_STAGE_KEYS),
    )
    session.add(run)
    project.status = "running"
    await session.flush()
    await emit_event(session, run, "queued", "", "Research run queued.")
    await session.commit()
    spawn(run.id)
    return _run_payload(run)


@router.get("/runs")
async def list_runs(
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    stmt = (
        select(ResearchRun, ResearchProject.title)
        .join(ResearchProject, ResearchProject.id == ResearchRun.project_id)
        .where(
            ResearchRun.workspace_id == workspace.id,
            or_(ResearchRun.requested_by == user.id, workspace.owner_id == user.id),
        )
        .order_by(ResearchRun.created_at.desc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return {"runs": [{**_run_payload(run), "project_title": title} for run, title in rows]}


@router.get("/runs/{run_id}")
async def get_run(
    run_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> dict:
    run = await _run(session, run_id, user, workspace)
    project = await session.get(ResearchProject, run.project_id)
    stages = list(
        (
            await session.execute(
                select(ResearchStage)
                .where(ResearchStage.run_id == run.id)
                .order_by(ResearchStage.ordinal)
            )
        )
        .scalars()
        .all()
    )
    gaps = await _gaps(session, run.id)
    report = (
        (await session.execute(select(ResearchReport).where(ResearchReport.run_id == run.id)))
        .scalars()
        .first()
    )
    coverage = (run.checkpoint or {}).get("coverage") or {}
    findings = (run.checkpoint or {}).get("findings") or []
    return {
        **_run_payload(run, project),
        "project": _project_payload(project, run) if project else None,
        "stages": _stages_payload(stages),
        "coverage": coverage,
        "findings": findings,
        "gaps": gaps,
        "report": _report_payload(report) if report else None,
        "active": is_active(run.id),
    }


@router.post("/runs/{run_id}/pause")
async def pause_run(
    run_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> dict:
    run = await _run(session, run_id, user, workspace)
    if run.status in TERMINAL:
        raise HTTPException(status.HTTP_409_CONFLICT, "Run has already finished")
    if run.status == "paused":
        return _run_payload(run)
    run.status = "paused"
    await emit_event(session, run, "paused", "", "Pause requested; finishing the current stage.")
    await session.commit()
    return _run_payload(run)


@router.post("/runs/{run_id}/resume")
async def resume_run(
    run_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> dict:
    run = await _run(session, run_id, user, workspace)
    if run.status == "cancelled":
        raise HTTPException(status.HTTP_409_CONFLICT, "Cancelled runs cannot be resumed")
    if run.status == "completed":
        return _run_payload(run)
    run.status = "running"
    run.error = None
    await emit_event(session, run, "resumed", "", "Run resumed from its last completed stage.")
    await session.commit()
    spawn(run.id)
    return _run_payload(run)


@router.post("/runs/{run_id}/cancel")
async def cancel_run(
    run_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> dict:
    run = await _run(session, run_id, user, workspace)
    if run.status in TERMINAL:
        return _run_payload(run)
    run.status = "cancelled"
    run.finished_at = datetime.now(UTC)
    project = await session.get(ResearchProject, run.project_id)
    if project:
        project.status = "cancelled"
    await emit_event(session, run, "cancelled", "", "Run cancelled by the user.")
    await session.commit()
    return _run_payload(run)


@router.get("/runs/{run_id}/stages")
async def list_stages(
    run_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> dict:
    run = await _run(session, run_id, user, workspace)
    stages = list(
        (
            await session.execute(
                select(ResearchStage)
                .where(ResearchStage.run_id == run.id)
                .order_by(ResearchStage.ordinal)
            )
        )
        .scalars()
        .all()
    )
    return {"stages": _stages_payload(stages)}


@router.get("/runs/{run_id}/events")
async def list_events(
    run_id: UUID,
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
) -> dict:
    run = await _run(session, run_id, user, workspace)
    rows = list(
        (
            await session.execute(
                select(ResearchEvent)
                .where(ResearchEvent.run_id == run.id, ResearchEvent.seq > after)
                .order_by(ResearchEvent.seq)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return {
        "events": [
            {
                "seq": row.seq,
                "type": row.type,
                "stage_key": row.stage_key,
                "message": row.message,
                "data": row.data,
                "created_at": row.created_at,
            }
            for row in rows
        ],
        "cursor": rows[-1].seq if rows else after,
    }


@router.get("/runs/{run_id}/evidence")
async def list_evidence(
    run_id: UUID,
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    subquestion: str | None = None,
    limit: int = Query(default=60, ge=1, le=200),
) -> dict:
    run = await _run(session, run_id, user, workspace)
    stmt = select(ResearchEvidence).where(ResearchEvidence.run_id == run.id)
    if subquestion:
        stmt = stmt.where(ResearchEvidence.subquestion == subquestion[:500])
    rows = list(
        (
            await session.execute(
                stmt.order_by(ResearchEvidence.score.desc(), ResearchEvidence.created_at).limit(
                    limit
                )
            )
        )
        .scalars()
        .all()
    )
    markers = (run.checkpoint or {}).get("markers") or {}
    return {
        "evidence": [
            evidence_payload(row, int(markers.get(str(row.id), index + 1)))
            for index, row in enumerate(rows)
        ],
        "total": len(rows),
    }


@router.get("/runs/{run_id}/comparison")
async def get_comparison(
    run_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> dict:
    run = await _run(session, run_id, user, workspace)
    rows = list(
        (
            await session.execute(
                select(ResearchComparison)
                .where(ResearchComparison.run_id == run.id)
                .order_by(ResearchComparison.created_at)
            )
        )
        .scalars()
        .all()
    )
    return {
        "entities": sorted({row.entity for row in rows}),
        "criteria": sorted({row.criterion for row in rows}),
        "cells": [
            {
                "id": str(row.id),
                "entity": row.entity,
                "criterion": row.criterion,
                "value": row.value,
                "summary": row.summary,
                "confidence": round(row.confidence, 4),
                "evidence_ids": row.evidence_ids,
            }
            for row in rows
        ],
    }


@router.get("/runs/{run_id}/contradictions")
async def get_contradictions(
    run_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> dict:
    run = await _run(session, run_id, user, workspace)
    rows = list(
        (
            await session.execute(
                select(ResearchContradiction)
                .where(ResearchContradiction.run_id == run.id)
                .order_by(ResearchContradiction.created_at)
            )
        )
        .scalars()
        .all()
    )
    return {
        "contradictions": [
            {
                "id": str(row.id),
                "topic": row.topic,
                "kind": row.kind,
                "severity": row.severity,
                "statement_a": row.statement_a,
                "statement_b": row.statement_b,
                "evidence_a_id": str(row.evidence_a_id) if row.evidence_a_id else None,
                "evidence_b_id": str(row.evidence_b_id) if row.evidence_b_id else None,
                "explanation": row.explanation,
                "is_confirmed": row.is_confirmed,
            }
            for row in rows
        ]
    }


@router.get("/runs/{run_id}/gaps")
async def get_gaps(
    run_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> dict:
    run = await _run(session, run_id, user, workspace)
    return {"gaps": await _gaps(session, run.id)}


@router.get("/runs/{run_id}/report")
async def get_report(
    run_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> dict:
    run = await _run(session, run_id, user, workspace)
    report = (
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
    if report is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No report has been generated yet")
    return _report_payload(report)


@router.get("/runs/{run_id}/report/export")
async def export_report(
    run_id: UUID,
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    format: Literal["markdown", "docx", "pdf"] = "markdown",
) -> Response:
    run = await _run(session, run_id, user, workspace)
    report = (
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
    if report is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No report has been generated yet")
    project = await session.get(ResearchProject, run.project_id)
    meta = {
        "question": project.question if project else "",
        "run_id": str(run.id),
        "coverage": (run.checkpoint or {}).get("coverage", {}).get("coverage_ratio"),
        "citation_audit": report.citation_audit,
    }
    from app.services.research.export import export_docx, export_markdown, export_pdf

    if format == "docx":
        content, media, ext = (
            export_docx(report.title, report.sections, meta),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "docx",
        )
    elif format == "pdf":
        content, media, ext = (
            export_pdf(report.title, report.sections, meta),
            "application/pdf",
            "pdf",
        )
    else:
        content, media, ext = (
            export_markdown(report.title, report.sections, meta),
            "text/markdown",
            "md",
        )
    filename = f"{_slug(report.title)}.{ext}"
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/runs/{run_id}/citations")
async def get_citations(
    run_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> dict:
    run = await _run(session, run_id, user, workspace)
    rows = list(
        (
            await session.execute(
                select(ResearchCitationCheck)
                .where(ResearchCitationCheck.run_id == run.id)
                .order_by(ResearchCitationCheck.marker, ResearchCitationCheck.created_at)
            )
        )
        .scalars()
        .all()
    )
    return {
        "checks": [
            {
                "marker": row.marker,
                "claim": row.claim,
                "evidence_id": str(row.evidence_id) if row.evidence_id else None,
                "status": row.status,
                "semantic_support": row.semantic_support,
                "overlap": round(row.overlap, 4),
                "detail": row.detail,
            }
            for row in rows
        ]
    }


# -- helpers ---------------------------------------------------------------
def _template(value: str) -> str:
    if value not in REPORT_TEMPLATES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unknown template; use one of {', '.join(REPORT_TEMPLATES)}",
        )
    return value


def _outline(template: str) -> list[str]:
    from app.services.research.schemas import template_outline

    return template_outline(template)


async def _project(session, project_id: UUID, user, workspace) -> ResearchProject:
    project = await session.get(ResearchProject, project_id)
    if (
        project is None
        or project.workspace_id != workspace.id
        or project.deleted_at is not None
        or not (project.created_by == user.id or workspace.owner_id == user.id)
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Research project not found")
    return project


async def _run(session, run_id: UUID, user, workspace) -> ResearchRun:
    run = await session.get(ResearchRun, run_id)
    if (
        run is None
        or run.workspace_id != workspace.id
        or not (run.requested_by == user.id or workspace.owner_id == user.id)
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Research run not found")
    return run


async def _gaps(session, run_id: UUID) -> list[dict]:
    rows = list(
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


def _project_payload(project: ResearchProject | None, run: ResearchRun | None) -> dict:
    if project is None:
        return {}
    return {
        "id": str(project.id),
        "title": project.title,
        "question": project.question,
        "mode": project.mode,
        "template": project.template,
        "space_ids": project.space_ids,
        "source_ids": project.source_ids,
        "options": project.options,
        "status": project.status,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
        "latest_run": (
            {"id": str(run.id), "status": run.status, "created_at": run.created_at} if run else None
        ),
    }


def _run_payload(run: ResearchRun, project: ResearchProject | None = None) -> dict:
    coverage = (run.checkpoint or {}).get("coverage") or {}
    return {
        "id": str(run.id),
        "project_id": str(run.project_id),
        "mode": run.mode,
        "template": run.template,
        "status": run.status,
        "cursor": run.cursor,
        "stage_count": run.stage_count,
        "progress": round(run.cursor / max(run.stage_count, 1), 4),
        "error": run.error,
        "stats": run.stats,
        "plan": run.plan,
        "coverage": coverage,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "question": project.question if project else None,
        "title": project.title if project else None,
    }


def _report_payload(report: ResearchReport) -> dict:
    return {
        "id": str(report.id),
        "run_id": str(report.run_id),
        "template": report.template,
        "title": report.title,
        "markdown": report.markdown,
        "sections": report.sections,
        "citation_audit": report.citation_audit,
        "word_count": report.word_count,
        "created_at": report.created_at,
        "markers": sorted({int(m) for m in MARKER_RE.findall(report.markdown)}),
    }


def _stage_summary(stage: ResearchStage) -> dict:
    output = stage.output or {}
    allowed = (
        "planner",
        "repair",
        "evidence_added",
        "per_subquestion",
        "coverage_ratio",
        "count",
        "kinds",
        "created",
        "attempted",
        "resolved",
        "filled_cells",
        "findings",
        "model_generated",
        "template",
        "word_count",
        "markers_total",
        "markers_valid",
        "claims_unsupported",
        "unsupported_claim_rate",
        "report_words",
        "documents",
        "open_gaps",
        "review_notes",
        "repaired",
        "formats",
        "reason",
        "citations_verified",
        "citations_missing",
        "evidence_total",
    )
    return {key: output[key] for key in allowed if key in output}


def _stages_payload(stages: list[ResearchStage]) -> list[dict]:
    existing = {stage.key: stage for stage in stages}
    payload = []
    for ordinal, key in enumerate(RESEARCH_STAGE_KEYS):
        stage = existing.get(key)
        if stage is None:
            payload.append(
                {
                    "key": key,
                    "ordinal": ordinal,
                    "status": "pending",
                    "attempt": 0,
                    "duration_ms": None,
                    "error": None,
                    "output": None,
                    "skipped": False,
                    "started_at": None,
                    "finished_at": None,
                }
            )
            continue
        skipped = stage.status == "skipped"
        payload.append(
            {
                "key": key,
                "ordinal": stage.ordinal,
                "status": "completed" if skipped else stage.status,
                "attempt": stage.attempt,
                "duration_ms": stage.duration_ms,
                "error": stage.error,
                "output": _stage_summary(stage),
                "skipped": skipped,
                "started_at": stage.started_at,
                "finished_at": stage.finished_at,
            }
        )
    return payload


def _slug(title: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", title).strip("-").lower()
    return (slug or "research-report")[:60]


__all__ = ["router"]
