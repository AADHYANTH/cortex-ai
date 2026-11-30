from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.deps import CurrentWorkspace, SessionDep
from app.models import Chunk, Conversation, Document, Entity, Job, Source
from app.schemas import StatsOut

router = APIRouter(tags=["workspace"])


@router.get("/stats", response_model=StatsOut)
async def stats(workspace: CurrentWorkspace, session: SessionDep):
    async def count(model, extra=None):
        stmt = select(func.count()).select_from(model).where(model.workspace_id == workspace.id)
        if extra is not None:
            stmt = stmt.where(extra)
        return int((await session.execute(stmt)).scalar_one())

    live_docs = (Document.deleted_at.is_(None),)
    documents = await count(Document, *live_docs)
    chunks = int(
        (
            await session.execute(
                select(func.count(Chunk.id))
                .join(Document, Document.id == Chunk.document_id)
                .where(Chunk.workspace_id == workspace.id, Document.deleted_at.is_(None))
            )
        ).scalar_one()
    )
    entities = await count(Entity)
    conversations = await count(Conversation)
    sources = await count(Source)
    storage = int(
        (
            await session.execute(
                select(func.coalesce(func.sum(Document.byte_size), 0)).where(
                    Document.workspace_id == workspace.id, Document.deleted_at.is_(None)
                )
            )
        ).scalar_one()
    )
    last = (
        await session.execute(
            select(func.max(Document.created_at)).where(
                Document.workspace_id == workspace.id, Document.deleted_at.is_(None)
            )
        )
    ).scalar_one()
    return StatsOut(
        documents=documents,
        chunks=chunks,
        entities=entities,
        conversations=conversations,
        sources=sources,
        storage_bytes=storage,
        last_ingested_at=last,
    )


@router.get("/jobs")
async def list_jobs(workspace: CurrentWorkspace, session: SessionDep, limit: int = 30):
    rows = (
        (
            await session.execute(
                select(Job)
                .where(Job.workspace_id == workspace.id)
                .order_by(Job.created_at.desc())
                .limit(min(limit, 100))
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(j.id),
            "kind": j.kind,
            "status": j.status,
            "payload": j.payload,
            "result": j.result,
            "error": j.error,
            "created_at": j.created_at,
            "finished_at": j.finished_at,
        }
        for j in rows
    ]


@router.get("/audit")
async def audit_log(
    workspace: CurrentWorkspace, session: SessionDep, limit: int = 50, action: str | None = None
):
    from app.models import AuditLog

    stmt = select(AuditLog).where(AuditLog.workspace_id == workspace.id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    rows = (
        (await session.execute(stmt.order_by(AuditLog.created_at.desc()).limit(min(limit, 200))))
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "action": r.action,
            "resource_type": r.resource_type,
            "resource_id": r.resource_id,
            "detail": r.detail,
            "ip": r.ip,
            "created_at": r.created_at,
        }
        for r in rows
    ]
