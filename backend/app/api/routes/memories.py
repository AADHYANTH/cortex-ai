"""Memory REST API: CRUD through the pipeline, search, versions, conflicts."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace, SessionDep
from app.models import (
    MemoryActivity,
    MemoryConflict,
    MemoryRecord,
    MemoryVersion,
)
from app.schemas import (
    MemoryActivityOut,
    MemoryConflictOut,
    MemoryConflictResolve,
    MemoryRecordIn,
    MemoryRecordOut,
    MemoryRecordUpdate,
    MemorySearchOut,
    MemoryStatsOut,
    MemoryVersionOut,
)
from app.services import memory as mem

router = APIRouter(prefix="/memories", tags=["memories"])


def _out(record: MemoryRecord) -> MemoryRecordOut:
    return MemoryRecordOut(
        id=record.id,
        category=record.category,
        title=record.title,
        content=record.content,
        origin=record.origin,
        status=record.status,
        confidence=record.confidence,
        importance=record.importance,
        provenance=record.provenance,
        version=record.version,
        confirmed_count=record.confirmed_count,
        created_at=record.created_at,
        updated_at=record.updated_at,
        expires_at=record.expires_at,
        superseded_by_id=record.superseded_by_id,
    )


async def _get_memory(session: AsyncSession, workspace_id: UUID, memory_id: UUID) -> MemoryRecord:
    record = await session.get(MemoryRecord, memory_id)
    if record is None or record.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="memory not found")
    return record


@router.get("", response_model=list[MemoryRecordOut])
async def list_memories(
    workspace: CurrentWorkspace,
    session: SessionDep,
    category: str | None = None,
    include_deleted: bool = False,
    limit: int = Query(default=100, le=500),
):
    stmt = (
        select(MemoryRecord)
        .where(MemoryRecord.workspace_id == workspace.id)
        .order_by(MemoryRecord.updated_at.desc())
        .limit(limit)
    )
    if not include_deleted:
        stmt = stmt.where(MemoryRecord.status != "deleted")
    if category:
        stmt = stmt.where(MemoryRecord.category == category)
    return [_out(r) for r in (await session.execute(stmt)).scalars().all()]


@router.post("", response_model=MemoryRecordOut, status_code=status.HTTP_201_CREATED)
async def create_memory(body: MemoryRecordIn, workspace: CurrentWorkspace, session: SessionDep):
    candidate = mem.Candidate(
        content=body.content,
        title=body.title,
        category=body.category,
        origin=body.origin if body.origin in mem.ORIGINS else "explicit",
        project_entity_id=body.project_entity_id,
        source_document_id=body.source_document_id,
        source_run_id=body.source_run_id,
        conversation_id=body.conversation_id,
        provenance=dict(body.provenance),
        confidence=body.confidence,
        importance=body.importance,
    )
    try:
        record, _conflict, rejection = await mem.record_memory(session, workspace.id, candidate)
    except mem.SensitiveContentError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"sensitive content not stored ({exc.kind})",
        ) from exc
    await session.commit()
    if record is None:
        raise HTTPException(status_code=422, detail=f"memory rejected: {rejection}")
    await session.refresh(record)
    return _out(record)


@router.get("/search", response_model=MemorySearchOut)
async def search_memories(
    workspace: CurrentWorkspace,
    session: SessionDep,
    q: str = Query(min_length=2),
    limit: int = Query(default=20, le=100),
):
    rows = await mem.search_workspace(session, workspace.id, q, limit=limit)
    return MemorySearchOut(query=q, results=[_out(r) for r in rows])


@router.get("/stats", response_model=MemoryStatsOut)
async def memory_stats(workspace: CurrentWorkspace, session: SessionDep):
    return await mem.workspace_memory_stats(session, workspace.id)


@router.get("/conflicts", response_model=list[MemoryConflictOut])
async def list_conflicts(
    workspace: CurrentWorkspace,
    session: SessionDep,
    pending_only: bool = True,
):
    stmt = (
        select(MemoryConflict)
        .where(MemoryConflict.workspace_id == workspace.id)
        .order_by(MemoryConflict.created_at.desc())
        .limit(100)
    )
    if pending_only:
        stmt = stmt.where(MemoryConflict.status == "pending")
    return [
        MemoryConflictOut(
            id=c.id,
            memory_id=c.memory_id,
            existing_memory_id=c.existing_memory_id,
            subject=c.subject,
            old_value=c.old_value,
            new_value=c.new_value,
            kind=c.kind,
            status=c.status,
            resolution=c.resolution,
            created_at=c.created_at,
            resolved_at=c.resolved_at,
        )
        for c in (await session.execute(stmt)).scalars().all()
    ]


@router.post("/conflicts/{conflict_id}/resolve", response_model=MemoryConflictOut)
async def resolve_conflict(
    conflict_id: UUID,
    body: MemoryConflictResolve,
    workspace: CurrentWorkspace,
    session: SessionDep,
    user: CurrentUser,
):
    conflict = await session.get(MemoryConflict, conflict_id)
    if conflict is None or conflict.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="conflict not found")
    if conflict.status != "pending":
        raise HTTPException(status_code=409, detail="conflict already resolved")

    existing = await _get_memory(session, workspace.id, conflict.existing_memory_id)
    resolution = body.resolution
    resolved_memory_id = existing.id

    if resolution == "supersede":
        content = body.content or conflict.new_value
        mem.check_sensitive(content)
        candidate = mem.Candidate(
            content=content,
            title=conflict.subject,
            category=existing.category,
            origin=existing.origin,
            confidence=1.0,
            importance=existing.importance,
            provenance={"resolved_from_conflict": str(conflict.id)},
        )
        record, _c, _r = await mem.record_memory(
            session, workspace.id, candidate, actor_id=user.id, detect_conflicts=False
        )
        if record is None:
            raise HTTPException(status_code=422, detail="replacement rejected by pipeline")
        await mem.supersede_memory(session, existing, record, actor_id=user.id)
        resolved_memory_id = record.id
    elif resolution == "replace":
        await mem.update_memory(
            session,
            existing,
            content=body.content or conflict.new_value,
            actor_id=user.id,
        )
    elif resolution == "keep_existing":
        existing.confirmed_count += 1
        existing.last_confirmed_at = datetime.now(UTC)
    # keep_both: no change to either record

    conflict.status = "resolved"
    conflict.resolution = resolution
    conflict.resolved_memory_id = resolved_memory_id
    conflict.resolved_at = datetime.now(UTC)
    session.add(
        MemoryActivity(
            workspace_id=workspace.id,
            memory_id=conflict.memory_id,
            action="conflict_resolved",
            detail={"resolution": resolution},
            actor_id=user.id,
        )
    )
    await session.commit()
    await session.refresh(conflict)
    return MemoryConflictOut(
        id=conflict.id,
        memory_id=conflict.memory_id,
        existing_memory_id=conflict.existing_memory_id,
        subject=conflict.subject,
        old_value=conflict.old_value,
        new_value=conflict.new_value,
        kind=conflict.kind,
        status=conflict.status,
        resolution=conflict.resolution,
        created_at=conflict.created_at,
        resolved_at=conflict.resolved_at,
    )


@router.post("/conflicts/{conflict_id}/dismiss", response_model=MemoryConflictOut)
async def dismiss_conflict(conflict_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    conflict = await session.get(MemoryConflict, conflict_id)
    if conflict is None or conflict.workspace_id != workspace.id:
        raise HTTPException(status_code=404, detail="conflict not found")
    if conflict.status != "pending":
        raise HTTPException(status_code=409, detail="conflict already resolved")
    conflict.status = "dismissed"
    conflict.resolved_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(conflict)
    return MemoryConflictOut(
        id=conflict.id,
        memory_id=conflict.memory_id,
        existing_memory_id=conflict.existing_memory_id,
        subject=conflict.subject,
        old_value=conflict.old_value,
        new_value=conflict.new_value,
        kind=conflict.kind,
        status=conflict.status,
        resolution=conflict.resolution,
        created_at=conflict.created_at,
        resolved_at=conflict.resolved_at,
    )


@router.get("/activity", response_model=list[MemoryActivityOut])
async def memory_activity(workspace: CurrentWorkspace, session: SessionDep, limit: int = 50):
    rows = (
        await session.execute(
            select(MemoryActivity)
            .where(MemoryActivity.workspace_id == workspace.id)
            .order_by(MemoryActivity.created_at.desc())
            .limit(limit)
        )
    ).scalars()
    return [
        MemoryActivityOut(
            id=a.id,
            memory_id=a.memory_id,
            action=a.action,
            detail=a.detail,
            created_at=a.created_at,
        )
        for a in rows
    ]


@router.get("/export")
async def export_memories(workspace: CurrentWorkspace, session: SessionDep):
    rows = (
        (
            await session.execute(
                select(MemoryRecord)
                .where(
                    MemoryRecord.workspace_id == workspace.id,
                    MemoryRecord.status == "active",
                )
                .order_by(MemoryRecord.category, MemoryRecord.updated_at)
            )
        )
        .scalars()
        .all()
    )
    lines = [f"# Memory export — {workspace.name}", ""]
    current_category = None
    for record in rows:
        if record.category != current_category:
            current_category = record.category
            lines += [f"## {current_category}", ""]
        lines.append(f"- {record.title}: {record.content}")
    lines.append("")
    return {"filename": "memory-export.md", "content": "\n".join(lines)}


@router.get("/{memory_id}", response_model=MemoryRecordOut)
async def get_memory(memory_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    return _out(await _get_memory(session, workspace.id, memory_id))


@router.get("/{memory_id}/versions", response_model=list[MemoryVersionOut])
async def memory_history(memory_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    await _get_memory(session, workspace.id, memory_id)
    rows = (
        await session.execute(
            select(MemoryVersion)
            .where(MemoryVersion.memory_id == memory_id)
            .order_by(MemoryVersion.version.desc())
        )
    ).scalars()
    return [
        MemoryVersionOut(
            id=v.id,
            version=v.version,
            content=v.content,
            summary=v.summary,
            superseded=v.superseded,
            created_at=v.created_at,
        )
        for v in rows
    ]


@router.patch("/{memory_id}", response_model=MemoryRecordOut)
async def correct_memory(
    memory_id: UUID,
    body: MemoryRecordUpdate,
    workspace: CurrentWorkspace,
    session: SessionDep,
    user: CurrentUser,
):
    record = await _get_memory(session, workspace.id, memory_id)
    if record.status == "deleted":
        raise HTTPException(status_code=409, detail="memory is deleted")
    try:
        await mem.update_memory(
            session, record, content=body.content, title=body.title, actor_id=user.id
        )
    except mem.SensitiveContentError as exc:
        raise HTTPException(
            status_code=422, detail=f"sensitive content not stored ({exc.kind})"
        ) from exc
    await session.commit()
    await session.refresh(record)
    return _out(record)


@router.delete("/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_memory(
    memory_id: UUID,
    workspace: CurrentWorkspace,
    session: SessionDep,
    user: CurrentUser,
):
    record = await _get_memory(session, workspace.id, memory_id)
    if record.status == "deleted":
        raise HTTPException(status_code=409, detail="memory already deleted")
    await mem.soft_delete_memory(session, record, reason="user_deleted", actor_id=user.id)
    await session.commit()
