from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, CurrentWorkspace, SessionDep
from app.models import NODE_KINDS, RELATIONS
from app.services.graph import (
    GraphConflict,
    GraphInvalid,
    GraphNotFound,
    approve_topic,
    corrections_log,
    create_topic,
    delete_edge,
    edge_detail,
    entity_detail,
    entity_expand,
    graph_overview,
    graph_stats,
    merge_entities,
    search_nodes,
    update_edge,
    update_entity,
)

router = APIRouter(prefix="/graph", tags=["graph"])


def _raise(exc: Exception) -> None:
    if isinstance(exc, GraphNotFound):
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    if isinstance(exc, GraphConflict):
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


class MergeRequest(BaseModel):
    into_id: UUID


class EntityPatch(BaseModel):
    name: str | None = None
    kind: str | None = None
    description: str | None = None
    aliases: list[str] | None = None


class EdgePatch(BaseModel):
    relation: str | None = Field(default=None)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    origin: str | None = None


class TopicRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    related_entity_id: UUID | None = None


class ApproveTopicRequest(BaseModel):
    description: str = ""


@router.get("")
async def get_graph(
    workspace: CurrentWorkspace,
    session: SessionDep,
    user: CurrentUser,
    limit: int = 80,
    q: str = "",
    kinds: str | None = None,
    relations: str | None = None,
    origin: str = "all",
    min_confidence: float = 0.0,
    include_documents: bool = True,
):
    if origin not in {"all", "confirmed", "inferred"}:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "origin must be all, confirmed or inferred"
        )
    return await graph_overview(
        session,
        workspace.id,
        user.id,
        limit=min(max(limit, 5), 400),
        kinds=[kinds] if kinds else None,
        relations=[relations] if relations else None,
        q=q,
        origin=origin,
        min_confidence=min(max(min_confidence, 0.0), 1.0),
        include_documents=include_documents,
    )


@router.get("/stats")
async def get_stats(workspace: CurrentWorkspace, session: SessionDep, user: CurrentUser):
    return await graph_stats(session, workspace.id, user.id)


@router.get("/search")
async def search(
    workspace: CurrentWorkspace,
    session: SessionDep,
    user: CurrentUser,
    q: str = "",
    limit: int = 20,
    kinds: str | None = None,
):
    return {
        "nodes": await search_nodes(
            session,
            workspace.id,
            user.id,
            q,
            limit=min(max(limit, 1), 50),
            kinds=[kinds] if kinds else None,
        )
    }


@router.get("/corrections")
async def get_corrections(workspace: CurrentWorkspace, session: SessionDep, limit: int = 20):
    return {"items": await corrections_log(session, workspace.id, min(max(limit, 1), 100))}


@router.get("/entities/{entity_id}")
async def get_entity(
    entity_id: UUID, workspace: CurrentWorkspace, session: SessionDep, user: CurrentUser
):
    try:
        return await entity_detail(session, workspace.id, user.id, entity_id)
    except GraphNotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Entity not found") from exc


@router.get("/edges/{edge_id}")
async def get_edge(
    edge_id: UUID, workspace: CurrentWorkspace, session: SessionDep, user: CurrentUser
):
    try:
        return await edge_detail(session, workspace.id, user.id, edge_id)
    except GraphNotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Relationship not found") from exc


@router.get("/entities/{entity_id}/expand")
async def expand_entity(
    entity_id: UUID,
    workspace: CurrentWorkspace,
    session: SessionDep,
    user: CurrentUser,
    limit: int = 40,
    kinds: str | None = None,
):
    try:
        return await entity_expand(
            session,
            workspace.id,
            user.id,
            entity_id,
            limit=min(max(limit, 1), 100),
            kinds=[kinds] if kinds else None,
        )
    except GraphNotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Entity not found") from exc


@router.patch("/entities/{entity_id}")
async def patch_entity(
    entity_id: UUID,
    body: EntityPatch,
    workspace: CurrentWorkspace,
    session: SessionDep,
    user: CurrentUser,
):
    if body.kind is not None and body.kind not in NODE_KINDS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown node kind")
    try:
        result = await update_entity(
            session,
            workspace.id,
            user.id,
            entity_id,
            name=body.name,
            kind=body.kind,
            description=body.description,
            aliases=body.aliases,
        )
        await session.commit()
        return result
    except (GraphNotFound, GraphConflict, GraphInvalid) as exc:
        await session.rollback()
        _raise(exc)


@router.post("/entities/{entity_id}/merge")
async def merge_entity(
    entity_id: UUID,
    body: MergeRequest,
    workspace: CurrentWorkspace,
    session: SessionDep,
    user: CurrentUser,
):
    try:
        result = await merge_entities(session, workspace.id, user.id, entity_id, body.into_id)
        await session.commit()
        return result
    except (GraphNotFound, GraphConflict, GraphInvalid) as exc:
        await session.rollback()
        _raise(exc)


@router.post("/entities/{entity_id}/approve-topic", status_code=status.HTTP_201_CREATED)
async def approve_entity_topic(
    entity_id: UUID,
    workspace: CurrentWorkspace,
    session: SessionDep,
    user: CurrentUser,
    body: ApproveTopicRequest | None = None,
):
    try:
        result = await approve_topic(
            session,
            workspace.id,
            user.id,
            entity_id,
            description=(body.description if body else ""),
        )
        await session.commit()
        return result
    except (GraphNotFound, GraphConflict, GraphInvalid) as exc:
        await session.rollback()
        _raise(exc)


@router.delete("/edges/{edge_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_edge(
    edge_id: UUID,
    workspace: CurrentWorkspace,
    session: SessionDep,
    user: CurrentUser,
    reason: str = "",
):
    try:
        await delete_edge(session, workspace.id, user.id, edge_id, reason)
        await session.commit()
    except (GraphNotFound, GraphConflict, GraphInvalid) as exc:
        await session.rollback()
        _raise(exc)


@router.patch("/edges/{edge_id}")
async def patch_edge(
    edge_id: UUID,
    body: EdgePatch,
    workspace: CurrentWorkspace,
    session: SessionDep,
    user: CurrentUser,
):
    if body.relation is not None and body.relation not in RELATIONS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown relation")
    try:
        result = await update_edge(
            session,
            workspace.id,
            user.id,
            edge_id,
            relation=body.relation,
            confidence=body.confidence,
            origin=body.origin,
        )
        await session.commit()
        return result
    except (GraphNotFound, GraphConflict, GraphInvalid) as exc:
        await session.rollback()
        _raise(exc)


@router.post("/topics", status_code=status.HTTP_201_CREATED)
async def post_topic(
    body: TopicRequest,
    workspace: CurrentWorkspace,
    session: SessionDep,
    user: CurrentUser,
):
    try:
        result = await create_topic(
            session,
            workspace.id,
            user.id,
            name=body.name,
            description=body.description,
            related_entity_id=body.related_entity_id,
        )
        await session.commit()
        return result
    except (GraphNotFound, GraphConflict, GraphInvalid) as exc:
        await session.rollback()
        _raise(exc)
