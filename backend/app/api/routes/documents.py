import json
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import func, select

from app.api.deps import CurrentUser, CurrentWorkspace, SessionDep, client_ip
from app.models import Chunk, Document
from app.schemas import ChunkOut, DocumentOut
from app.services.ingestion import (
    DuplicateDocument,
    IngestRejected,
    delete_document,
    ingest_upload,
    reindex_document,
)

router = APIRouter(prefix="/documents", tags=["documents"])


def _to_out(document: Document, chunk_count: int) -> DocumentOut:
    return DocumentOut(
        id=document.id,
        title=document.title,
        original_filename=document.original_filename,
        mime_type=document.mime_type,
        byte_size=document.byte_size,
        page_count=document.page_count,
        status=document.status,
        error=document.error,
        metadata=document.metadata_ or {},
        chunk_count=chunk_count,
        created_at=document.created_at,
        updated_at=document.updated_at,
    )


async def _get_document(session: SessionDep, workspace_id: UUID, document_id: UUID) -> Document:
    document = (
        await session.execute(
            select(Document).where(
                Document.id == document_id,
                Document.workspace_id == workspace_id,
                Document.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if not document:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return document


@router.get("", response_model=list[DocumentOut])
async def list_documents(
    workspace: CurrentWorkspace,
    session: SessionDep,
    q: str | None = None,
    status_filter: str | None = None,
    limit: int = 100,
):
    counts = (
        select(Chunk.document_id, func.count(Chunk.id).label("n"))
        .group_by(Chunk.document_id)
        .subquery()
    )
    stmt = (
        select(Document, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.document_id == Document.id)
        .where(Document.workspace_id == workspace.id, Document.deleted_at.is_(None))
    )
    if q:
        stmt = stmt.where(Document.title.ilike(f"%{q}%"))
    if status_filter:
        stmt = stmt.where(Document.status == status_filter)
    stmt = stmt.order_by(Document.created_at.desc()).limit(min(limit, 200))
    rows = (await session.execute(stmt)).all()
    return [_to_out(doc, int(n)) for doc, n in rows]


@router.post("", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: SessionDep,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    source_id: UUID | None = Form(default=None),
):
    data = await file.read()
    try:
        document = await ingest_upload(
            session,
            workspace.id,
            user.id,
            file.filename or "upload.txt",
            file.content_type or "",
            data,
            title=title,
            source_id=source_id,
            ip=client_ip(request),
        )
    except DuplicateDocument as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {"message": "This file is already indexed", "document_id": str(exc.document_id)},
        ) from exc
    except IngestRejected as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {
                "message": exc.reason,
                "document_id": str(exc.document_id) if exc.document_id else None,
            },
        ) from exc
    count = int((document.metadata_ or {}).get("chunk_count", 0))
    return _to_out(document, count)


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(document_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    document = await _get_document(session, workspace.id, document_id)
    count = (
        await session.execute(select(func.count(Chunk.id)).where(Chunk.document_id == document.id))
    ).scalar_one()
    return _to_out(document, int(count))


@router.get("/{document_id}/chunks", response_model=list[ChunkOut])
async def get_chunks(
    document_id: UUID, workspace: CurrentWorkspace, session: SessionDep, limit: int = 200
):
    await _get_document(session, workspace.id, document_id)
    chunks = (
        (
            await session.execute(
                select(Chunk)
                .where(Chunk.document_id == document_id)
                .order_by(Chunk.ordinal)
                .limit(min(limit, 500))
            )
        )
        .scalars()
        .all()
    )
    return [
        ChunkOut(
            id=c.id,
            ordinal=c.ordinal,
            content=c.content,
            heading_path=c.heading_path,
            page_from=c.page_from,
            page_to=c.page_to,
            line_from=c.line_from,
            line_to=c.line_to,
            token_count=c.token_count,
        )
        for c in chunks
    ]


@router.post("/{document_id}/reindex", response_model=DocumentOut)
async def reindex(
    document_id: UUID,
    request: Request,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: SessionDep,
):
    document = await _get_document(session, workspace.id, document_id)
    try:
        count = await reindex_document(session, document, user.id, client_ip(request))
    except IngestRejected as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, exc.reason) from exc
    await session.refresh(document)
    return _to_out(document, count)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_document(
    document_id: UUID,
    request: Request,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: SessionDep,
):
    document = await _get_document(session, workspace.id, document_id)
    await delete_document(session, document, user.id, client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{document_id}/export")
async def export_document(document_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    document = await _get_document(session, workspace.id, document_id)
    chunks = (
        (
            await session.execute(
                select(Chunk).where(Chunk.document_id == document.id).order_by(Chunk.ordinal)
            )
        )
        .scalars()
        .all()
    )
    payload = {
        "exported_at": datetime.now(UTC).isoformat(),
        "document": {
            "id": str(document.id),
            "title": document.title,
            "original_filename": document.original_filename,
            "mime_type": document.mime_type,
            "byte_size": document.byte_size,
            "page_count": document.page_count,
            "status": document.status,
            "created_at": document.created_at.isoformat(),
            "provenance": {
                "content_sha256": document.content_hash.split(":deleted:")[0],
                "ingestion": document.metadata_,
                "source_id": str(document.source_id) if document.source_id else None,
            },
        },
        "chunks": [
            {
                "id": str(c.id),
                "ordinal": c.ordinal,
                "heading_path": c.heading_path,
                "page_from": c.page_from,
                "page_to": c.page_to,
                "line_from": c.line_from,
                "line_to": c.line_to,
                "token_count": c.token_count,
                "content": c.content,
            }
            for c in chunks
        ],
    }
    safe = "".join(
        ch if ch.isalnum() or ch in "-_." else "_" for ch in (document.title or "document")
    ).strip("._")[:60]
    if not safe:
        safe = "document"
    filename = f"{safe}.json"
    return Response(
        content=json.dumps(payload, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{document_id}/audit")
async def document_audit(document_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    await _get_document(session, workspace.id, document_id)
    from app.models import AuditLog

    rows = (
        (
            await session.execute(
                select(AuditLog)
                .where(AuditLog.resource_id == str(document_id))
                .order_by(AuditLog.created_at.desc())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "action": r.action,
            "detail": r.detail,
            "created_at": r.created_at,
            "ip": r.ip,
        }
        for r in rows
    ]
