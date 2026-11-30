"""Knowledge graph queries and human corrections.

Every read path filters through :func:`accessible_document_ids`, so a node or a
relationship supported only by a document the caller cannot read never appears —
neither as a node, nor in an edge, evidence snippet or statistic.
"""

from collections import Counter
from uuid import UUID

from sqlalchemy import Text, and_, cast, delete, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    NODE_KINDS,
    RELATIONS,
    Chunk,
    ChunkEntity,
    Document,
    Edge,
    EdgeEvidence,
    Entity,
    GraphCorrection,
    SuppressedEdge,
)
from app.services.permissions import accessible_document_ids


class GraphNotFound(Exception):
    pass


class GraphConflict(Exception):
    pass


class GraphInvalid(Exception):
    pass


def _accessible_chunks(user_id: UUID, workspace_id: UUID):
    docs = accessible_document_ids(user_id, workspace_id)
    return select(Chunk.id).where(Chunk.document_id.in_(docs))


def _visible_entities(user_id: UUID, workspace_id: UUID):
    chunks = _accessible_chunks(user_id, workspace_id)
    docs = accessible_document_ids(user_id, workspace_id)
    return or_(
        exists(
            select(ChunkEntity.entity_id).where(
                ChunkEntity.entity_id == Entity.id,
                ChunkEntity.chunk_id.in_(chunks),
            )
        ),
        and_(Entity.kind == "document", Entity.document_id.in_(docs)),
        and_(Entity.kind == "topic", Entity.is_approved.is_(True)),
    )


def _visible_edges(user_id: UUID, workspace_id: UUID):
    chunks = _accessible_chunks(user_id, workspace_id)
    return or_(
        exists(
            select(EdgeEvidence.id).where(
                EdgeEvidence.edge_id == Edge.id,
                EdgeEvidence.chunk_id.in_(chunks),
            )
        ),
        Edge.created_by.is_not(None),
    )


def _entity_base(user_id: UUID, workspace_id: UUID):
    return select(Entity).where(
        Entity.workspace_id == workspace_id,
        Entity.is_approved.is_(True),
        Entity.merged_into_id.is_(None),
        _visible_entities(user_id, workspace_id),
    )


def _edge_base(user_id: UUID, workspace_id: UUID):
    return select(Edge).where(
        Edge.workspace_id == workspace_id,
        _visible_edges(user_id, workspace_id),
    )


def _node(entity: Entity, degree: int = 0) -> dict:
    return {
        "id": str(entity.id),
        "name": entity.name,
        "kind": entity.kind,
        "mention_count": entity.mention_count,
        "degree": degree,
        "origin": entity.origin,
        "confidence": entity.confidence,
        "is_approved": entity.is_approved,
        "aliases": entity.aliases or [],
        "description": entity.description or "",
        "document_id": str(entity.document_id) if entity.document_id else None,
    }


def _edge(edge: Edge, evidence_count: int | None = None) -> dict:
    return {
        "id": str(edge.id),
        "source": str(edge.src_entity_id),
        "target": str(edge.dst_entity_id),
        "relation": edge.relation,
        "weight": edge.weight,
        "origin": edge.origin,
        "confidence": edge.confidence,
        "evidence_count": (edge.evidence_count if evidence_count is None else evidence_count),
    }


def _parse_list(values: list[str] | None) -> list[str]:
    if not values:
        return []
    result: list[str] = []
    for value in values:
        result.extend(part.strip() for part in value.split(",") if part.strip())
    return result


async def graph_overview(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: UUID,
    *,
    limit: int = 80,
    kinds: list[str] | None = None,
    relations: list[str] | None = None,
    q: str = "",
    origin: str = "all",
    min_confidence: float = 0.0,
    include_documents: bool = True,
) -> dict:
    kind_filter = _parse_list(kinds)
    relation_filter = _parse_list(relations)

    node_stmt = _entity_base(user_id, workspace_id)
    if kind_filter:
        node_stmt = node_stmt.where(Entity.kind.in_(kind_filter))
    if not include_documents:
        node_stmt = node_stmt.where(Entity.kind != "document")
    if q.strip():
        needle = f"%{q.strip().lower()}%"
        node_stmt = node_stmt.where(
            or_(
                func.lower(Entity.name).like(needle),
                func.lower(cast(Entity.aliases, Text)).like(needle),
            )
        )
    node_stmt = node_stmt.order_by(
        Entity.mention_count.desc(), Entity.name.asc(), Entity.id.asc()
    ).limit(limit)
    entities = (await session.execute(node_stmt)).scalars().all()
    ids = [entity.id for entity in entities]

    edges: list[Edge] = []
    if ids:
        edge_stmt = _edge_base(user_id, workspace_id).where(
            Edge.src_entity_id.in_(ids), Edge.dst_entity_id.in_(ids)
        )
        if relation_filter:
            edge_stmt = edge_stmt.where(Edge.relation.in_(relation_filter))
        if origin in {"confirmed", "inferred"}:
            edge_stmt = edge_stmt.where(Edge.origin == origin)
        if min_confidence > 0:
            edge_stmt = edge_stmt.where(Edge.confidence >= min_confidence)
        edges = (
            (await session.execute(edge_stmt.order_by(Edge.weight.desc()).limit(3000)))
            .scalars()
            .all()
        )

    degrees: Counter[str] = Counter()
    for edge in edges:
        degrees[str(edge.src_entity_id)] += 1
        degrees[str(edge.dst_entity_id)] += 1

    nodes = [_node(entity, degrees[str(entity.id)]) for entity in entities]
    edge_payload = [_edge(edge) for edge in edges]

    kinds_count = Counter(node["kind"] for node in nodes)
    relation_count = Counter(edge["relation"] for edge in edge_payload)
    confirmed = sum(1 for edge in edge_payload if edge["origin"] == "confirmed")
    inferred = sum(1 for edge in edge_payload if edge["origin"] == "inferred")

    return {
        "nodes": nodes,
        "edges": edge_payload,
        "stats": {
            "node_count": len(nodes),
            "edge_count": len(edge_payload),
            "by_kind": dict(sorted(kinds_count.items())),
            "by_relation": dict(sorted(relation_count.items())),
            "confirmed_edges": confirmed,
            "inferred_edges": inferred,
            "truncated": len(nodes) >= limit,
            "filters": {
                "kinds": kind_filter,
                "relations": relation_filter,
                "q": q.strip(),
                "origin": origin,
                "min_confidence": min_confidence,
            },
        },
    }


async def graph_stats(session: AsyncSession, workspace_id: UUID, user_id: UUID) -> dict:
    entity_rows = (
        await session.execute(
            select(Entity.kind, func.count())
            .where(
                Entity.workspace_id == workspace_id,
                Entity.is_approved.is_(True),
                Entity.merged_into_id.is_(None),
                _visible_entities(user_id, workspace_id),
            )
            .group_by(Entity.kind)
        )
    ).all()
    edge_rows = (
        await session.execute(
            select(Edge.relation, Edge.origin, func.count())
            .where(Edge.workspace_id == workspace_id, _visible_edges(user_id, workspace_id))
            .group_by(Edge.relation, Edge.origin)
        )
    ).all()
    top = (
        (
            await session.execute(
                _entity_base(user_id, workspace_id)
                .order_by(Entity.mention_count.desc(), Entity.name.asc())
                .limit(8)
            )
        )
        .scalars()
        .all()
    )
    by_relation: Counter[str] = Counter()
    by_origin: Counter[str] = Counter()
    edge_total = 0
    for relation, origin, count in edge_rows:
        by_relation[relation] += count
        by_origin[origin] += count
        edge_total += count
    by_kind = {kind: count for kind, count in entity_rows}
    node_total = sum(by_kind.values())
    return {
        "node_count": node_total,
        "edge_count": edge_total,
        "by_kind": dict(sorted(by_kind.items())),
        "by_relation": dict(sorted(by_relation.items())),
        "by_origin": dict(sorted(by_origin.items())),
        "confirmed_edges": by_origin.get("confirmed", 0),
        "inferred_edges": by_origin.get("inferred", 0),
        "documents": by_kind.get("document", 0),
        "topics": by_kind.get("topic", 0),
        "average_degree": round((2 * edge_total / node_total), 2) if node_total else 0.0,
        "top_entities": [_node(entity) for entity in top],
    }


async def _get_entity(
    session: AsyncSession, workspace_id: UUID, user_id: UUID, entity_id: UUID
) -> Entity:
    entity = (
        await session.execute(_entity_base(user_id, workspace_id).where(Entity.id == entity_id))
    ).scalar_one_or_none()
    if entity is None:
        raise GraphNotFound("Entity not found")
    return entity


def _location(chunk: Chunk) -> str:
    parts: list[str] = []
    if chunk.page_from:
        parts.append(f"p. {chunk.page_from}")
    if chunk.heading_path:
        parts.append(chunk.heading_path)
    parts.append(f"chunk {chunk.ordinal + 1}")
    return " · ".join(parts)


async def _evidence_for(
    session: AsyncSession, workspace_id: UUID, user_id: UUID, edge_ids: list[UUID]
) -> dict[str, list[dict]]:
    if not edge_ids:
        return {}
    rows = (
        await session.execute(
            select(EdgeEvidence, Chunk, Document)
            .join(Chunk, Chunk.id == EdgeEvidence.chunk_id)
            .join(Document, Document.id == Chunk.document_id)
            .where(
                EdgeEvidence.edge_id.in_(edge_ids),
                Chunk.document_id.in_(accessible_document_ids(user_id, workspace_id)),
            )
            .order_by(EdgeEvidence.char_start)
        )
    ).all()
    grouped: dict[str, list[dict]] = {}
    for evidence, chunk, document in rows:
        grouped.setdefault(str(evidence.edge_id), []).append(
            {
                "chunk_id": str(chunk.id),
                "document_id": str(document.id),
                "document_title": document.title,
                "quote": evidence.quote,
                "char_start": evidence.char_start,
                "char_end": evidence.char_end,
                "location": _location(chunk),
                "origin": evidence.origin,
                "confidence": evidence.confidence,
            }
        )
    return grouped


async def entity_detail(
    session: AsyncSession, workspace_id: UUID, user_id: UUID, entity_id: UUID
) -> dict:
    entity = await _get_entity(session, workspace_id, user_id, entity_id)
    edges = (
        (
            await session.execute(
                _edge_base(user_id, workspace_id)
                .where(
                    or_(
                        Edge.src_entity_id == entity.id,
                        Edge.dst_entity_id == entity.id,
                    )
                )
                .order_by(Edge.weight.desc())
            )
        )
        .scalars()
        .all()
    )

    neighbour_ids = {
        edge.dst_entity_id if edge.src_entity_id == entity.id else edge.src_entity_id
        for edge in edges
    }
    neighbours = {}
    if neighbour_ids:
        rows = (
            (
                await session.execute(
                    _entity_base(user_id, workspace_id).where(Entity.id.in_(neighbour_ids))
                )
            )
            .scalars()
            .all()
        )
        neighbours = {row.id: row for row in rows}

    visible_edges = [
        edge
        for edge in edges
        if (edge.dst_entity_id if edge.src_entity_id == entity.id else edge.src_entity_id)
        in neighbours
    ]
    evidence = await _evidence_for(
        session, workspace_id, user_id, [edge.id for edge in visible_edges]
    )

    relationships = []
    degree = 0
    for edge in visible_edges:
        other_id = edge.dst_entity_id if edge.src_entity_id == entity.id else edge.src_entity_id
        other = neighbours[other_id]
        degree += 1
        payload = _edge(edge)
        payload["direction"] = "outgoing" if edge.src_entity_id == entity.id else "incoming"
        payload["other"] = {
            "id": str(other.id),
            "name": other.name,
            "kind": other.kind,
            "mention_count": other.mention_count,
        }
        payload["evidence"] = evidence.get(str(edge.id), [])
        relationships.append(payload)

    detail = _node(entity, degree)
    detail["relationships"] = relationships
    detail["neighbours"] = [
        _node(neighbour) for neighbour in sorted(neighbours.values(), key=lambda n: n.name)
    ]
    document = None
    if entity.document_id:
        document = await session.get(Document, entity.document_id)
    detail["source_document"] = (
        {"id": str(document.id), "title": document.title} if document else None
    )
    return detail


async def edge_detail(
    session: AsyncSession, workspace_id: UUID, user_id: UUID, edge_id: UUID
) -> dict:
    edge = (
        await session.execute(
            _edge_base(user_id, workspace_id).where(
                Edge.id == edge_id, Edge.workspace_id == workspace_id
            )
        )
    ).scalar_one_or_none()
    if edge is None:
        raise GraphNotFound("Relationship not found")
    src = (
        await session.execute(
            _entity_base(user_id, workspace_id).where(Entity.id == edge.src_entity_id)
        )
    ).scalar_one_or_none()
    dst = (
        await session.execute(
            _entity_base(user_id, workspace_id).where(Entity.id == edge.dst_entity_id)
        )
    ).scalar_one_or_none()
    if src is None or dst is None:
        raise GraphNotFound("Relationship not found")
    payload = _edge(edge)
    payload["source_node"] = _node(src)
    payload["target_node"] = _node(dst)
    payload["evidence"] = (await _evidence_for(session, workspace_id, user_id, [edge.id])).get(
        str(edge.id), []
    )
    return payload


async def entity_expand(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: UUID,
    entity_id: UUID,
    *,
    limit: int = 40,
    kinds: list[str] | None = None,
) -> dict:
    await _get_entity(session, workspace_id, user_id, entity_id)
    kind_filter = _parse_list(kinds)
    edges = (
        (
            await session.execute(
                _edge_base(user_id, workspace_id)
                .where(or_(Edge.src_entity_id == entity_id, Edge.dst_entity_id == entity_id))
                .order_by(Edge.weight.desc())
                .limit(limit * 4)
            )
        )
        .scalars()
        .all()
    )
    neighbour_ids = [
        edge.dst_entity_id if edge.src_entity_id == entity_id else edge.src_entity_id
        for edge in edges
    ]
    if not neighbour_ids:
        return {"nodes": [], "edges": []}
    node_stmt = _entity_base(user_id, workspace_id).where(Entity.id.in_(neighbour_ids))
    if kind_filter:
        node_stmt = node_stmt.where(Entity.kind.in_(kind_filter))
    nodes = (await session.execute(node_stmt)).scalars().all()
    allowed = {node.id for node in nodes}
    selected = [
        edge
        for edge in edges
        if (edge.dst_entity_id if edge.src_entity_id == entity_id else edge.src_entity_id)
        in allowed
    ][:limit]
    return {
        "nodes": [_node(node) for node in nodes[:limit]],
        "edges": [_edge(edge) for edge in selected],
    }


async def search_nodes(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: UUID,
    q: str,
    *,
    limit: int = 20,
    kinds: list[str] | None = None,
) -> list[dict]:
    needle = f"%{q.strip().lower()}%"
    if not q.strip():
        return []
    stmt = _entity_base(user_id, workspace_id).where(
        or_(
            func.lower(Entity.name).like(needle),
            func.lower(cast(Entity.aliases, Text)).like(needle),
        )
    )
    kind_filter = _parse_list(kinds)
    if kind_filter:
        stmt = stmt.where(Entity.kind.in_(kind_filter))
    rows = (
        (
            await session.execute(
                stmt.order_by(Entity.mention_count.desc(), Entity.name.asc()).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [_node(row) for row in rows]


async def _record(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: UUID,
    action: str,
    resource_type: str,
    resource_id: str,
    detail: dict,
) -> None:
    session.add(
        GraphCorrection(
            workspace_id=workspace_id,
            user_id=user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            detail=detail,
        )
    )


async def merge_entities(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: UUID,
    source_id: UUID,
    target_id: UUID,
) -> dict:
    if source_id == target_id:
        raise GraphInvalid("An entity cannot be merged into itself")
    source = await _get_entity(session, workspace_id, user_id, source_id)
    target = await _get_entity(session, workspace_id, user_id, target_id)

    chunk_ids = (
        (
            await session.execute(
                select(ChunkEntity.chunk_id).where(ChunkEntity.entity_id == source.id)
            )
        )
        .scalars()
        .all()
    )
    for chunk_id in chunk_ids:
        await session.execute(
            pg_insert(ChunkEntity.__table__)
            .values(chunk_id=chunk_id, entity_id=target.id)
            .on_conflict_do_nothing()
        )
    await session.execute(delete(ChunkEntity).where(ChunkEntity.entity_id == source.id))

    edges = (
        (
            await session.execute(
                select(Edge).where(
                    or_(Edge.src_entity_id == source.id, Edge.dst_entity_id == source.id)
                )
            )
        )
        .scalars()
        .all()
    )
    merged = 0
    removed = 0
    for edge in edges:
        new_src = target.id if edge.src_entity_id == source.id else edge.src_entity_id
        new_dst = target.id if edge.dst_entity_id == source.id else edge.dst_entity_id
        if new_src == new_dst:
            await session.delete(edge)
            removed += 1
            continue
        existing = (
            await session.execute(
                select(Edge).where(
                    Edge.id != edge.id,
                    Edge.src_entity_id == new_src,
                    Edge.dst_entity_id == new_dst,
                    Edge.relation == edge.relation,
                )
            )
        ).scalar_one_or_none()
        if existing:
            existing.weight += edge.weight
            existing.evidence_count += edge.evidence_count
            existing.confidence = max(existing.confidence, edge.confidence)
            if edge.origin == "confirmed":
                existing.origin = "confirmed"
            evidence_rows = (
                (await session.execute(select(EdgeEvidence).where(EdgeEvidence.edge_id == edge.id)))
                .scalars()
                .all()
            )
            for evidence in evidence_rows:
                clash = (
                    await session.execute(
                        select(EdgeEvidence.id).where(
                            EdgeEvidence.edge_id == existing.id,
                            EdgeEvidence.chunk_id == evidence.chunk_id,
                            EdgeEvidence.char_start == evidence.char_start,
                        )
                    )
                ).scalar_one_or_none()
                if clash:
                    await session.delete(evidence)
                else:
                    evidence.edge_id = existing.id
            await session.delete(edge)
            merged += 1
        else:
            edge.src_entity_id = new_src
            edge.dst_entity_id = new_dst
        await session.flush()

    target.mention_count += source.mention_count
    target.aliases = sorted(
        {
            *(target.aliases or []),
            *(source.aliases or []),
            source.name,
        }
        - {target.name}
    )
    source.mention_count = 0
    source.merged_into_id = target.id
    await _record(
        session,
        workspace_id,
        user_id,
        "entity.merged",
        "entity",
        str(source.id),
        {
            "into": str(target.id),
            "source_name": source.name,
            "target_name": target.name,
            "merged_edges": merged,
            "removed_self_edges": removed,
        },
    )
    await session.flush()
    return {"merged_into": _node(target), "source_id": str(source.id)}


async def delete_edge(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: UUID,
    edge_id: UUID,
    reason: str = "",
) -> None:
    edge = (
        await session.execute(
            select(Edge).where(Edge.id == edge_id, Edge.workspace_id == workspace_id)
        )
    ).scalar_one_or_none()
    if edge is None:
        raise GraphNotFound("Relationship not found")
    src = await session.get(Entity, edge.src_entity_id)
    dst = await session.get(Entity, edge.dst_entity_id)
    if src is None or dst is None:
        raise GraphNotFound("Relationship endpoint not found")

    suppressed = (
        await session.execute(
            select(SuppressedEdge.id).where(
                SuppressedEdge.workspace_id == workspace_id,
                SuppressedEdge.src_normalized == src.normalized_name,
                SuppressedEdge.dst_normalized == dst.normalized_name,
                SuppressedEdge.relation == edge.relation,
            )
        )
    ).scalar_one_or_none()
    if suppressed is None:
        session.add(
            SuppressedEdge(
                workspace_id=workspace_id,
                src_normalized=src.normalized_name,
                dst_normalized=dst.normalized_name,
                relation=edge.relation,
                reason=reason,
                created_by=user_id,
            )
        )
    await _record(
        session,
        workspace_id,
        user_id,
        "edge.deleted",
        "edge",
        str(edge.id),
        {
            "source": src.name,
            "target": dst.name,
            "relation": edge.relation,
            "reason": reason,
        },
    )
    await session.delete(edge)
    await session.flush()


async def update_edge(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: UUID,
    edge_id: UUID,
    *,
    relation: str | None = None,
    confidence: float | None = None,
    origin: str | None = None,
) -> dict:
    edge = (
        await session.execute(
            select(Edge).where(Edge.id == edge_id, Edge.workspace_id == workspace_id)
        )
    ).scalar_one_or_none()
    if edge is None:
        raise GraphNotFound("Relationship not found")
    if relation is not None:
        if relation not in RELATIONS:
            raise GraphInvalid(f"Unknown relation: {relation}")
        clash = (
            await session.execute(
                select(Edge.id).where(
                    Edge.id != edge.id,
                    Edge.src_entity_id == edge.src_entity_id,
                    Edge.dst_entity_id == edge.dst_entity_id,
                    Edge.relation == relation,
                )
            )
        ).scalar_one_or_none()
        if clash:
            raise GraphConflict("That relationship already exists")
        edge.relation = relation
    if confidence is not None:
        if not 0.0 <= confidence <= 1.0:
            raise GraphInvalid("Confidence must be between 0 and 1")
        edge.confidence = confidence
    if origin is not None:
        if origin not in {"confirmed", "inferred"}:
            raise GraphInvalid("Origin must be confirmed or inferred")
        edge.origin = origin
    await _record(
        session,
        workspace_id,
        user_id,
        "edge.updated",
        "edge",
        str(edge.id),
        {"relation": edge.relation, "confidence": edge.confidence, "origin": edge.origin},
    )
    await session.flush()
    return _edge(edge)


async def update_entity(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: UUID,
    entity_id: UUID,
    *,
    name: str | None = None,
    kind: str | None = None,
    description: str | None = None,
    aliases: list[str] | None = None,
) -> dict:
    entity = await _get_entity(session, workspace_id, user_id, entity_id)
    if kind is not None and kind not in NODE_KINDS:
        raise GraphInvalid(f"Unknown node kind: {kind}")
    if name is not None:
        cleaned = name.strip()
        if not cleaned:
            raise GraphInvalid("Name cannot be empty")
        normalized = cleaned.lower()
        clash = (
            await session.execute(
                select(Entity.id).where(
                    Entity.workspace_id == workspace_id,
                    Entity.normalized_name == normalized,
                    Entity.kind == (kind or entity.kind),
                    Entity.id != entity.id,
                )
            )
        ).scalar_one_or_none()
        if clash:
            raise GraphConflict("Another node already uses that name and kind")
        entity.name = cleaned
        entity.normalized_name = normalized
        entity.origin = "manual"
    if kind is not None:
        entity.kind = kind
        entity.origin = "manual"
    if description is not None:
        entity.description = description
    if aliases is not None:
        entity.aliases = sorted({alias.strip() for alias in aliases if alias.strip()})
    entity.is_approved = True
    await _record(
        session,
        workspace_id,
        user_id,
        "entity.updated",
        "entity",
        str(entity.id),
        {"name": entity.name, "kind": entity.kind, "aliases": entity.aliases},
    )
    await session.flush()
    return _node(entity)


async def create_topic(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: UUID,
    *,
    name: str,
    description: str = "",
    related_entity_id: UUID | None = None,
) -> dict:
    cleaned = name.strip()
    if not cleaned:
        raise GraphInvalid("Topic name cannot be empty")
    normalized = cleaned.lower()
    topic = (
        await session.execute(
            select(Entity).where(
                Entity.workspace_id == workspace_id,
                Entity.normalized_name == normalized,
                Entity.kind == "topic",
            )
        )
    ).scalar_one_or_none()
    if topic is None:
        topic = Entity(
            workspace_id=workspace_id,
            name=cleaned,
            normalized_name=normalized,
            kind="topic",
            origin="manual",
            is_approved=True,
            confidence=1.0,
            description=description,
        )
        session.add(topic)
        await session.flush()
    else:
        topic.is_approved = True
        topic.merged_into_id = None
        if description:
            topic.description = description

    if related_entity_id is not None:
        related = await _get_entity(session, workspace_id, user_id, related_entity_id)
        exists_edge = (
            await session.execute(
                select(Edge.id).where(
                    Edge.src_entity_id == topic.id,
                    Edge.dst_entity_id == related.id,
                    Edge.relation == "related_to",
                )
            )
        ).scalar_one_or_none()
        if exists_edge is None:
            session.add(
                Edge(
                    workspace_id=workspace_id,
                    src_entity_id=topic.id,
                    dst_entity_id=related.id,
                    relation="related_to",
                    weight=1.0,
                    origin="confirmed",
                    confidence=1.0,
                    evidence_count=0,
                    created_by=user_id,
                )
            )
    await _record(
        session,
        workspace_id,
        user_id,
        "topic.approved",
        "entity",
        str(topic.id),
        {"name": topic.name, "related_entity_id": str(related_entity_id or "")},
    )
    await session.flush()
    payload = _node(topic)
    payload["approved"] = True
    return payload


async def approve_topic(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: UUID,
    entity_id: UUID,
    description: str = "",
) -> dict:
    entity = await _get_entity(session, workspace_id, user_id, entity_id)
    return await create_topic(
        session,
        workspace_id,
        user_id,
        name=entity.name,
        description=description or f"Approved from {entity.kind} node.",
        related_entity_id=entity.id,
    )


async def corrections_log(session: AsyncSession, workspace_id: UUID, limit: int = 20) -> list[dict]:
    rows = (
        (
            await session.execute(
                select(GraphCorrection)
                .where(GraphCorrection.workspace_id == workspace_id)
                .order_by(GraphCorrection.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(row.id),
            "action": row.action,
            "resource_type": row.resource_type,
            "resource_id": row.resource_id,
            "detail": row.detail,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


async def suppress_edge_pair(
    session: AsyncSession,
    workspace_id: UUID,
    src: Entity,
    dst: Entity,
    relation: str,
) -> None:
    """Internal helper used by tests and bulk tools to keep a deleted edge deleted."""
    existing = (
        await session.execute(
            select(SuppressedEdge.id).where(
                SuppressedEdge.workspace_id == workspace_id,
                SuppressedEdge.src_normalized == src.normalized_name,
                SuppressedEdge.dst_normalized == dst.normalized_name,
                SuppressedEdge.relation == relation,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            SuppressedEdge(
                workspace_id=workspace_id,
                src_normalized=src.normalized_name,
                dst_normalized=dst.normalized_name,
                relation=relation,
            )
        )


__all__ = [
    "GraphConflict",
    "GraphInvalid",
    "GraphNotFound",
    "approve_topic",
    "corrections_log",
    "create_topic",
    "delete_edge",
    "entity_detail",
    "entity_expand",
    "graph_overview",
    "graph_stats",
    "merge_entities",
    "search_nodes",
    "update_edge",
    "update_entity",
]
