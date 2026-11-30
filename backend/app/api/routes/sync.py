"""Sync REST API: connector sources, jobs, cancel, history and snapshots."""

from pathlib import PurePosixPath
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import CurrentWorkspace, SessionDep
from app.models import (
    DeletionTombstone,
    DocumentVersion,
    SourceSnapshot,
    SyncItemState,
    SyncJob,
    SyncSource,
)
from app.services import sync_runner

router = APIRouter(tags=["sync"])


class SyncSourceIn(BaseModel):
    connector: str = Field(pattern="^(folder|git|upload|collection)$")
    name: str = Field(min_length=1, max_length=200)
    config: dict = {}
    schedule_seconds: int | None = Field(default=None, ge=30)


class SyncSourceOut(BaseModel):
    id: UUID
    connector: str
    name: str
    config: dict
    schedule_seconds: int | None
    status: str
    status_detail: str
    last_synced_at: object | None
    checkpoint: dict


class SyncJobOut(BaseModel):
    id: UUID
    source_id: UUID
    kind: str
    status: str
    attempt: int
    max_attempts: int
    progress: int
    detail: dict
    error: str | None
    created_at: object
    started_at: object | None
    finished_at: object | None


class SnapshotOut(BaseModel):
    id: UUID
    source_id: UUID
    revision: str
    added: int
    changed: int
    deleted: int
    renamed: int
    summary: dict
    created_at: object


def _source_out(source: SyncSource) -> SyncSourceOut:
    return SyncSourceOut(
        id=source.id,
        connector=source.connector,
        name=source.name,
        config=source.config,
        schedule_seconds=source.schedule_seconds,
        status=source.status,
        status_detail=source.status_detail,
        last_synced_at=source.last_synced_at,
        checkpoint=source.checkpoint,
    )


def _job_out(job: SyncJob) -> SyncJobOut:
    return SyncJobOut(
        id=job.id,
        source_id=job.source_id,
        kind=job.kind,
        status=job.status,
        attempt=job.attempt,
        max_attempts=job.max_attempts,
        progress=job.progress,
        detail=job.detail,
        error=job.error,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


async def _get_source(session, workspace_id: UUID, source_id: UUID) -> SyncSource:
    source = await session.get(SyncSource, source_id)
    if source is None or source.workspace_id != workspace_id or source.deleted_at is not None:
        raise HTTPException(status_code=404, detail="sync source not found")
    return source


@router.get("/sync/sources", response_model=list[SyncSourceOut])
async def list_sources(workspace: CurrentWorkspace, session: SessionDep):
    rows = (
        await session.execute(
            select(SyncSource)
            .where(SyncSource.workspace_id == workspace.id, SyncSource.deleted_at.is_(None))
            .order_by(SyncSource.created_at)
        )
    ).scalars()
    return [_source_out(s) for s in rows]


@router.post("/sync/sources", response_model=SyncSourceOut, status_code=status.HTTP_201_CREATED)
async def create_source(body: SyncSourceIn, workspace: CurrentWorkspace, session: SessionDep):
    if body.connector == "folder":
        root = (body.config or {}).get("root", "")
        if not root:
            raise HTTPException(status_code=422, detail="folder connector requires config.root")
        if not str(root).startswith("/"):
            raise HTTPException(status_code=422, detail="folder root must be an absolute path")
        if ".." in PurePosixPath(str(root)).parts:
            raise HTTPException(
                status_code=422, detail="folder root must not contain '..' segments"
            )
    if body.connector == "git":
        url = (body.config or {}).get("repo_url", "")
        if not url.startswith("https://"):
            raise HTTPException(status_code=422, detail="git connector requires an https repo_url")
    source = SyncSource(
        workspace_id=workspace.id,
        user_id=workspace.owner_id,
        connector=body.connector,
        name=body.name,
        config=body.config or {},
        schedule_seconds=body.schedule_seconds,
        status="pending",
    )
    session.add(source)
    await session.commit()
    await session.refresh(source)
    return _source_out(source)


@router.get("/sync/sources/{source_id}", response_model=SyncSourceOut)
async def get_source(source_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    return _source_out(await _get_source(session, workspace.id, source_id))


@router.delete("/sync/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(source_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    source = await _get_source(session, workspace.id, source_id)
    from datetime import UTC, datetime

    source.deleted_at = datetime.now(UTC)
    source.status = "disabled"
    session.add(
        DeletionTombstone(
            workspace_id=workspace.id,
            resource_type="sync_source",
            resource_id=source.id,
            reason="user_deleted",
        )
    )
    await session.commit()


@router.get("/sync/sources/{source_id}/snapshots", response_model=list[SnapshotOut])
async def source_snapshots(source_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    await _get_source(session, workspace.id, source_id)
    rows = (
        await session.execute(
            select(SourceSnapshot)
            .where(SourceSnapshot.source_id == source_id)
            .order_by(SourceSnapshot.created_at.desc())
            .limit(50)
        )
    ).scalars()
    return [
        SnapshotOut(
            id=s.id,
            source_id=s.source_id,
            revision=s.revision,
            added=s.added,
            changed=s.changed,
            deleted=s.deleted,
            renamed=s.renamed,
            summary=s.summary,
            created_at=s.created_at,
        )
        for s in rows
    ]


@router.get("/sync/sources/{source_id}/items")
async def source_items(source_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    await _get_source(session, workspace.id, source_id)
    rows = (
        await session.execute(
            select(SyncItemState)
            .where(SyncItemState.source_id == source_id, SyncItemState.state == "synced")
            .order_by(SyncItemState.item_key)
        )
    ).scalars()
    return {
        "items": [
            {
                "item_key": s.item_key,
                "content_hash": s.content_hash,
                "document_id": str(s.document_id) if s.document_id else None,
                "size": s.size,
                "updated_at": s.updated_at,
            }
            for s in rows
        ]
    }


@router.get("/sync/jobs", response_model=list[SyncJobOut])
async def list_jobs(
    workspace: CurrentWorkspace,
    session: SessionDep,
    limit: int = Query(default=50, le=200),
):
    rows = (
        await session.execute(
            select(SyncJob)
            .where(SyncJob.workspace_id == workspace.id)
            .order_by(SyncJob.created_at.desc())
            .limit(limit)
        )
    ).scalars()
    return [_job_out(j) for j in rows]


@router.post(
    "/sync/sources/{source_id}/jobs",
    response_model=SyncJobOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_sync(source_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    # A deleted source must answer 409 (not the _get_source 404) so callers
    # can distinguish "deleted" from "never existed".
    source = await session.get(SyncSource, source_id)
    if source is None or source.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="sync source not found")
    tomb = (
        await session.execute(
            select(DeletionTombstone).where(
                DeletionTombstone.resource_type == "sync_source",
                DeletionTombstone.resource_id == source.id,
            )
        )
    ).scalar_one_or_none()
    if tomb is not None or source.deleted_at is not None:
        raise HTTPException(status_code=409, detail="source was deleted")
    job = SyncJob(workspace_id=workspace.id, source_id=source.id, created_by=workspace.owner_id)
    session.add(job)
    await session.commit()
    await session.refresh(job)
    sync_runner.spawn(job.id)
    return _job_out(job)


@router.get("/sync/jobs/{job_id}", response_model=SyncJobOut)
async def get_job(job_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    job = await session.get(SyncJob, job_id)
    if job is None or job.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="job not found")
    return _job_out(job)


@router.post("/sync/jobs/{job_id}/cancel", response_model=SyncJobOut)
async def cancel_job(job_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    job = await session.get(SyncJob, job_id)
    if job is None or job.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="job not found")
    ok = await sync_runner.request_cancel(job_id)
    if not ok:
        raise HTTPException(status_code=409, detail="job is not cancellable")
    await session.refresh(job)
    return _job_out(job)


@router.get("/documents/{document_id}/versions")
async def document_versions(document_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    rows = (
        await session.execute(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.version.desc())
        )
    ).scalars()
    return {
        "document_id": str(document_id),
        "versions": [
            {
                "version": v.version,
                "content_hash": v.content_hash,
                "revision": v.revision,
                "summary": v.summary,
                "byte_size": v.byte_size,
                "is_current": v.is_current,
                "created_at": v.created_at,
            }
            for v in rows
        ],
    }
