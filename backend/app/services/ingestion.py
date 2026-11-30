import hashlib
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, func, literal, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import (
    Chunk,
    ChunkEntity,
    Document,
    Edge,
    EdgeEvidence,
    Entity,
    Job,
    SuppressedEdge,
    Workspace,
)
from app.services.chunking import approx_tokens, chunk_code, chunk_markdown, chunk_pages
from app.services.embeddings import get_embedder
from app.services.entities import extract_mentions, extract_relations
from app.services.model_config import embedding_config
from app.services.parser import filename_blocked, parse_document, scan_for_secrets
from app.services.permissions import ensure_default_space
from app.services.security_audit import record_audit

settings = get_settings()


class IngestRejected(Exception):
    def __init__(self, reason: str, document_id: UUID | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.document_id = document_id


class DuplicateDocument(Exception):
    def __init__(self, document_id: UUID) -> None:
        super().__init__("Document already indexed")
        self.document_id = document_id


def _storage_file(workspace_id: UUID, document_id: UUID, suffix: str) -> Path:
    folder = settings.storage_path / str(workspace_id)
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{document_id}{suffix}"


def _build_chunks(parsed, filename: str):
    if parsed.kind == "pdf":
        return chunk_pages(parsed.pages, settings.chunk_chars, settings.chunk_overlap)
    if parsed.kind == "code":
        return chunk_code(parsed.text)
    return chunk_markdown(parsed.text, settings.chunk_chars, settings.chunk_overlap)


async def _ensure_document_node(session: AsyncSession, document: Document) -> UUID:
    """Every indexed document is a graph node, so content can be navigated from it."""
    stmt = (
        pg_insert(Entity)
        .values(
            workspace_id=document.workspace_id,
            name=document.title or document.original_filename,
            normalized_name=f"doc:{document.id}",
            kind="document",
            mention_count=0,
            confidence=1.0,
            origin="extracted",
            document_id=document.id,
        )
        .on_conflict_do_update(
            constraint="uq_entity",
            set_={"name": document.title or document.original_filename},
        )
        .returning(Entity.id)
    )
    return (await session.execute(stmt)).scalar_one()


def _suppression_key(src: str, dst: str, relation: str) -> tuple[str, str, str]:
    return (src, dst, relation)


async def _upsert_edge(
    session: AsyncSession,
    workspace_id: UUID,
    src_id: UUID,
    dst_id: UUID,
    relation: str,
    origin: str,
    confidence: float,
    chunk: Chunk,
    quote: str,
    char_start: int,
    char_end: int,
) -> UUID:
    values: dict = {
        "weight": Edge.weight + 1,
        "evidence_count": Edge.evidence_count + 1,
        "confidence": func.greatest(Edge.confidence, confidence),
        "evidence_chunk_id": chunk.id,
        "updated_at": func.now(),
    }
    if origin == "confirmed":
        values["origin"] = literal("confirmed")
    stmt = (
        pg_insert(Edge)
        .values(
            workspace_id=workspace_id,
            src_entity_id=src_id,
            dst_entity_id=dst_id,
            relation=relation,
            weight=1.0,
            origin=origin,
            confidence=confidence,
            evidence_count=1,
            evidence_chunk_id=chunk.id,
        )
        .on_conflict_do_update(constraint="uq_edge", set_=values)
        .returning(Edge.id)
    )
    edge_id = (await session.execute(stmt)).scalar_one()
    await session.execute(
        pg_insert(EdgeEvidence)
        .values(
            edge_id=edge_id,
            chunk_id=chunk.id,
            quote=quote[:1000],
            char_start=char_start,
            char_end=char_end,
            origin=origin,
            confidence=confidence,
        )
        .on_conflict_do_nothing(constraint="uq_edge_evidence")
    )
    return edge_id


async def _link_entities(
    session: AsyncSession,
    workspace_id: UUID,
    document_entity_id: UUID,
    chunk: Chunk,
    suppressed: set[tuple[str, str, str]],
) -> None:
    text = chunk.content
    mentions = extract_mentions(text)

    entity_ids: dict[tuple[str, str], UUID] = {}
    for mention in mentions:
        key = (mention.normalized, mention.kind)
        if key in entity_ids:
            continue
        stmt = (
            pg_insert(Entity)
            .values(
                workspace_id=workspace_id,
                name=mention.name,
                normalized_name=mention.normalized,
                kind=mention.kind,
                mention_count=1,
            )
            .on_conflict_do_update(
                constraint="uq_entity",
                set_={
                    "mention_count": Entity.mention_count + 1,
                    "updated_at": func.now(),
                },
            )
            .returning(Entity.id)
        )
        entity_id = (await session.execute(stmt)).scalar_one()
        entity_ids[key] = entity_id
        await session.execute(
            pg_insert(ChunkEntity)
            .values(chunk_id=chunk.id, entity_id=entity_id)
            .on_conflict_do_nothing()
        )
        await _upsert_edge(
            session,
            workspace_id,
            document_entity_id,
            entity_id,
            "discusses",
            "confirmed",
            1.0,
            chunk,
            " ".join(text.split())[:200],
            0,
            0,
        )

    for relation in extract_relations(text, mentions):
        src_id = entity_ids.get((relation.src.normalized, relation.src.kind))
        dst_id = entity_ids.get((relation.dst.normalized, relation.dst.kind))
        if not src_id or not dst_id or src_id == dst_id:
            continue
        if (
            _suppression_key(relation.src.normalized, relation.dst.normalized, relation.relation)
            in suppressed
        ):
            continue
        await _upsert_edge(
            session,
            workspace_id,
            src_id,
            dst_id,
            relation.relation,
            relation.origin,
            relation.confidence,
            chunk,
            relation.quote,
            relation.char_start,
            relation.char_end,
        )


async def _index_document(
    session: AsyncSession,
    document: Document,
    data: bytes,
    filename: str,
    content_type: str,
    embed_config=None,
) -> int:
    parsed = parse_document(filename, data, content_type)
    document.title = document.title or parsed.title
    document.page_count = parsed.page_count
    document.metadata_ = {**(document.metadata_ or {}), "parser_kind": parsed.kind}

    drafts = _build_chunks(parsed, filename)
    if not drafts:
        raise IngestRejected("No extractable text found (the file may be scanned or empty)")

    embedder = get_embedder(embed_config)
    vectors = embedder.embed([d.content for d in drafts])

    chunks: list[Chunk] = []
    for draft, vector in zip(drafts, vectors, strict=True):
        chunk = Chunk(
            document_id=document.id,
            workspace_id=document.workspace_id,
            ordinal=draft.ordinal,
            content=draft.content,
            token_count=approx_tokens(draft.content),
            heading_path=draft.heading_path[:500],
            page_from=draft.page_from,
            page_to=draft.page_to,
            line_from=draft.line_from,
            line_to=draft.line_to,
            metadata_=draft.metadata,
            embedding=vector,
        )
        session.add(chunk)
        chunks.append(chunk)
    await session.flush()

    document_entity_id = await _ensure_document_node(session, document)
    suppressed = {
        (src, dst, relation)
        for src, dst, relation in (
            await session.execute(
                select(
                    SuppressedEdge.src_normalized,
                    SuppressedEdge.dst_normalized,
                    SuppressedEdge.relation,
                ).where(SuppressedEdge.workspace_id == document.workspace_id)
            )
        ).all()
    }
    for chunk in chunks:
        await _link_entities(session, document.workspace_id, document_entity_id, chunk, suppressed)

    document.status = "ready"
    document.error = None
    document.metadata_ = {
        **document.metadata_,
        "chunk_count": len(chunks),
        "embedding_model": embedder.id,
        "embedding_dim": embedder.dim,
        "indexed_at": datetime.now(UTC).isoformat(),
    }
    return len(chunks)


async def ingest_upload(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: UUID,
    filename: str,
    content_type: str,
    data: bytes,
    title: str | None = None,
    source_id: UUID | None = None,
    space_id: UUID | None = None,
    ip: str = "",
    metadata: dict | None = None,
) -> Document:
    blocked = filename_blocked(filename)
    if blocked:
        raise IngestRejected(blocked)
    if len(data) > settings.max_upload_bytes:
        raise IngestRejected(
            f"File exceeds the {settings.max_upload_bytes // (1024 * 1024)} MB limit"
        )
    if not data:
        raise IngestRejected("Uploaded file is empty")

    content_hash = hashlib.sha256(data).hexdigest()
    existing = (
        await session.execute(
            select(Document).where(
                Document.workspace_id == workspace_id,
                Document.content_hash == content_hash,
                Document.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if existing:
        raise DuplicateDocument(existing.id)

    text_preview = ""
    if Path(filename).suffix.lower() not in {".pdf", ".docx"}:
        text_preview = data[:2_000_000].decode("utf-8", errors="ignore")
    secret = scan_for_secrets(text_preview) if text_preview else None

    workspace = await session.get(Workspace, workspace_id)
    embed_config = embedding_config(workspace)
    if space_id is None:
        space_id = (await ensure_default_space(session, workspace_id)).id

    document = Document(
        workspace_id=workspace_id,
        source_id=source_id,
        space_id=space_id,
        title=(title or Path(filename).stem)[:400],
        original_filename=filename[:400],
        mime_type=content_type or "application/octet-stream",
        content_hash=content_hash,
        byte_size=len(data),
        status="processing",
        metadata_=dict(metadata or {}),
    )
    session.add(document)
    await session.flush()

    job = Job(
        workspace_id=workspace_id,
        kind="ingest_document",
        status="running",
        payload={"document_id": str(document.id), "filename": filename},
        started_at=datetime.now(UTC),
    )
    session.add(job)
    await session.flush()

    if secret:
        document.status = "failed"
        document.error = secret
        document.metadata_ = {"rejected": True}
        job.status = "failed"
        job.error = secret
        job.finished_at = datetime.now(UTC)
        await record_audit(
            session,
            workspace_id,
            user_id,
            "document.rejected",
            "document",
            str(document.id),
            {"reason": secret},
            ip,
        )
        await session.commit()
        raise IngestRejected(secret, document.id)

    suffix = Path(filename).suffix.lower()[:12]
    target = _storage_file(workspace_id, document.id, suffix)
    target.write_bytes(data)
    document.storage_path = str(target)

    try:
        chunk_count = await _index_document(
            session, document, data, filename, content_type, embed_config
        )
    except IngestRejected as exc:
        document.status = "failed"
        document.error = exc.reason
        job.status = "failed"
        job.error = exc.reason
        job.finished_at = datetime.now(UTC)
        await session.commit()
        raise
    except Exception as exc:  # noqa: BLE001 - recorded and surfaced to the caller
        document.status = "failed"
        document.error = type(exc).__name__
        job.status = "failed"
        job.error = type(exc).__name__
        job.finished_at = datetime.now(UTC)
        await session.commit()
        raise IngestRejected(f"Indexing failed: {type(exc).__name__}", document.id) from exc

    job.status = "succeeded"
    job.result = {"document_id": str(document.id), "chunk_count": chunk_count}
    job.finished_at = datetime.now(UTC)
    await record_audit(
        session,
        workspace_id,
        user_id,
        "document.ingested",
        "document",
        str(document.id),
        {"filename": filename, "chunk_count": chunk_count},
        ip,
    )
    await session.commit()
    await session.refresh(document)
    return document


async def _remove_chunks(session: AsyncSession, chunk_ids: list[UUID]) -> None:
    """Delete chunks and keep every edge's provenance aggregates accurate."""
    if not chunk_ids:
        return
    affected = set(
        (
            await session.execute(
                select(EdgeEvidence.edge_id).where(EdgeEvidence.chunk_id.in_(chunk_ids))
            )
        )
        .scalars()
        .all()
    )
    await session.execute(delete(ChunkEntity).where(ChunkEntity.chunk_id.in_(chunk_ids)))
    await session.execute(delete(Chunk).where(Chunk.id.in_(chunk_ids)))
    await session.flush()

    for edge_id in affected:
        rows = (
            await session.execute(
                select(EdgeEvidence.origin, EdgeEvidence.confidence).where(
                    EdgeEvidence.edge_id == edge_id
                )
            )
        ).all()
        edge = await session.get(Edge, edge_id)
        if edge is None:
            continue
        if not rows:
            if edge.created_by is None:
                await session.delete(edge)
            else:
                edge.evidence_count = 0
                edge.confidence = 0.5
            continue
        edge.evidence_count = len(rows)
        edge.confidence = max(row.confidence for row in rows)
        edge.origin = "confirmed" if any(row.origin == "confirmed" for row in rows) else "inferred"


async def reindex_document(
    session: AsyncSession, document: Document, user_id: UUID, ip: str = ""
) -> int:
    path = Path(document.storage_path)
    if not path.exists():
        raise IngestRejected("Original file is no longer stored; re-upload the document")
    data = path.read_bytes()

    chunk_ids = (
        (await session.execute(select(Chunk.id).where(Chunk.document_id == document.id)))
        .scalars()
        .all()
    )
    await _remove_chunks(session, list(chunk_ids))

    document.status = "processing"
    await session.flush()
    workspace = await session.get(Workspace, document.workspace_id)
    try:
        count = await _index_document(
            session,
            document,
            data,
            document.original_filename,
            document.mime_type,
            embedding_config(workspace),
        )
    except Exception as exc:  # noqa: BLE001
        document.status = "failed"
        document.error = type(exc).__name__
        await session.commit()
        raise IngestRejected(f"Reindex failed: {type(exc).__name__}", document.id) from exc

    await record_audit(
        session,
        document.workspace_id,
        user_id,
        "document.reindexed",
        "document",
        str(document.id),
        {"chunk_count": count},
        ip,
    )
    await session.commit()
    return count


async def delete_document(
    session: AsyncSession, document: Document, user_id: UUID, ip: str = ""
) -> None:
    chunk_ids = (
        (await session.execute(select(Chunk.id).where(Chunk.document_id == document.id)))
        .scalars()
        .all()
    )
    if chunk_ids:
        entity_ids = set(
            (
                await session.execute(
                    select(ChunkEntity.entity_id).where(ChunkEntity.chunk_id.in_(chunk_ids))
                )
            )
            .scalars()
            .all()
        )
        await _remove_chunks(session, list(chunk_ids))
        if entity_ids:
            remaining = set(
                (
                    await session.execute(
                        select(ChunkEntity.entity_id).where(ChunkEntity.entity_id.in_(entity_ids))
                    )
                )
                .scalars()
                .all()
            )
            orphaned = entity_ids - remaining
            if orphaned:
                await session.execute(
                    delete(Entity).where(
                        Entity.id.in_(orphaned),
                        Entity.kind.notin_(("document", "topic")),
                        Entity.origin == "extracted",
                    )
                )

    # The document node and its discussing edges go with the document.
    await session.execute(delete(Entity).where(Entity.document_id == document.id))

    path = Path(document.storage_path) if document.storage_path else None
    if path and path.exists():
        path.unlink()

    document.deleted_at = datetime.now(UTC)
    document.status = "deleted"
    document.storage_path = ""
    document.original_filename = ""
    document.content_hash = hashlib.sha256(
        f"{document.content_hash}:deleted:{document.id}".encode()
    ).hexdigest()
    await record_audit(
        session,
        document.workspace_id,
        user_id,
        "document.deleted",
        "document",
        str(document.id),
        {"title": document.title},
        ip,
    )
    await session.commit()
