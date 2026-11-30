"""Knowledge spaces, membership grants, source access scope and model settings."""

import re
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import delete, func, select

from app.api.deps import CurrentWorkspace, SessionDep
from app.models import (
    Document,
    Source,
    SourceGrant,
    Space,
    SpaceGrant,
    User,
    WorkspaceMember,
)
from app.schemas import (
    GrantIn,
    ModelSettingsIn,
    SourceIn,
    SourceScopeIn,
    SpaceIn,
    SpaceOut,
)
from app.services.model_config import (
    embedding_config,
    model_settings_view,
    validate_model_update,
)
from app.services.permissions import ensure_default_space

router = APIRouter(tags=["spaces"])


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:60] or "space"


async def _space_view(session, space: Space) -> SpaceOut:
    count = (
        await session.execute(
            select(func.count(Document.id)).where(
                Document.space_id == space.id, Document.deleted_at.is_(None)
            )
        )
    ).scalar_one()
    grants = (
        (await session.execute(select(SpaceGrant.user_id).where(SpaceGrant.space_id == space.id)))
        .scalars()
        .all()
    )
    return SpaceOut(
        id=space.id,
        name=space.name,
        slug=space.slug,
        description=space.description,
        is_private=space.is_private,
        document_count=int(count),
        granted_user_ids=list(grants),
        created_at=space.created_at,
    )


async def _get_space(session, workspace_id: UUID, space_id: UUID) -> Space:
    space = (
        await session.execute(
            select(Space).where(Space.id == space_id, Space.workspace_id == workspace_id)
        )
    ).scalar_one_or_none()
    if space is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Space not found")
    return space


@router.get("/spaces", response_model=list[SpaceOut])
async def list_spaces(workspace: CurrentWorkspace, session: SessionDep):
    await ensure_default_space(session, workspace.id)
    await session.commit()
    rows = (
        (
            await session.execute(
                select(Space).where(Space.workspace_id == workspace.id).order_by(Space.created_at)
            )
        )
        .scalars()
        .all()
    )
    return [await _space_view(session, space) for space in rows]


@router.post("/spaces", response_model=SpaceOut, status_code=status.HTTP_201_CREATED)
async def create_space(body: SpaceIn, workspace: CurrentWorkspace, session: SessionDep):
    slug = _slug(body.name)
    existing = (
        await session.execute(
            select(Space).where(Space.workspace_id == workspace.id, Space.slug == slug)
        )
    ).scalar_one_or_none()
    if existing:
        slug = f"{slug}-{str(existing.id)[:4]}"
    space = Space(
        workspace_id=workspace.id,
        name=body.name.strip(),
        slug=slug,
        description=body.description,
        is_private=body.is_private,
    )
    session.add(space)
    await session.commit()
    return await _space_view(session, space)


@router.patch("/spaces/{space_id}", response_model=SpaceOut)
async def update_space(
    space_id: UUID, body: SpaceIn, workspace: CurrentWorkspace, session: SessionDep
):
    space = await _get_space(session, workspace.id, space_id)
    space.name = body.name.strip()
    space.description = body.description
    space.is_private = body.is_private
    await session.commit()
    return await _space_view(session, space)


@router.delete("/spaces/{space_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_space(space_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    space = await _get_space(session, workspace.id, space_id)
    if space.slug == "general":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The default space cannot be deleted")
    await session.execute(
        Document.__table__.update().where(Document.space_id == space.id).values(space_id=None)
    )
    await session.delete(space)
    await session.commit()


@router.post("/spaces/{space_id}/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def move_document(
    space_id: UUID, document_id: UUID, workspace: CurrentWorkspace, session: SessionDep
):
    await _get_space(session, workspace.id, space_id)
    document = (
        await session.execute(
            select(Document).where(
                Document.id == document_id, Document.workspace_id == workspace.id
            )
        )
    ).scalar_one_or_none()
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    document.space_id = space_id
    await session.commit()


@router.post("/spaces/{space_id}/grants", status_code=status.HTTP_201_CREATED)
async def grant_space(
    space_id: UUID, body: GrantIn, workspace: CurrentWorkspace, session: SessionDep
):
    await _get_space(session, workspace.id, space_id)
    user = await session.get(User, body.user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    exists = (
        await session.execute(
            select(SpaceGrant).where(
                SpaceGrant.space_id == space_id, SpaceGrant.user_id == body.user_id
            )
        )
    ).scalar_one_or_none()
    if exists is None:
        session.add(SpaceGrant(space_id=space_id, user_id=body.user_id))
        await session.commit()
    return {"space_id": str(space_id), "user_id": str(body.user_id)}


@router.delete("/spaces/{space_id}/grants/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_space(
    space_id: UUID, user_id: UUID, workspace: CurrentWorkspace, session: SessionDep
):
    await _get_space(session, workspace.id, space_id)
    await session.execute(
        delete(SpaceGrant).where(SpaceGrant.space_id == space_id, SpaceGrant.user_id == user_id)
    )
    await session.commit()


@router.get("/workspace/members")
async def members(workspace: CurrentWorkspace, session: SessionDep):
    rows = (
        await session.execute(
            select(WorkspaceMember, User)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(WorkspaceMember.workspace_id == workspace.id)
            .order_by(WorkspaceMember.created_at)
        )
    ).all()
    return [{"id": str(user.id), "email": user.email, "role": member.role} for member, user in rows]


@router.post("/workspace/members", status_code=status.HTTP_201_CREATED)
async def add_member(body: GrantIn, workspace: CurrentWorkspace, session: SessionDep):
    user = await session.get(User, body.user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    existing = await session.get(
        WorkspaceMember, {"workspace_id": workspace.id, "user_id": body.user_id}
    )
    if existing is None:
        session.add(WorkspaceMember(workspace_id=workspace.id, user_id=body.user_id, role="member"))
        await session.commit()
    return {"workspace_id": str(workspace.id), "user_id": str(body.user_id), "role": "member"}


@router.get("/sources")
async def list_sources(workspace: CurrentWorkspace, session: SessionDep):
    rows = (
        (
            await session.execute(
                select(Source)
                .where(Source.workspace_id == workspace.id)
                .order_by(Source.created_at)
            )
        )
        .scalars()
        .all()
    )
    result = []
    for source in rows:
        grants = (
            (
                await session.execute(
                    select(SourceGrant.user_id).where(SourceGrant.source_id == source.id)
                )
            )
            .scalars()
            .all()
        )
        result.append(
            {
                "id": str(source.id),
                "kind": source.kind,
                "name": source.name,
                "is_approved": source.is_approved,
                "access_scope": source.access_scope,
                "granted_user_ids": [str(g) for g in grants],
                "config": source.config,
                "last_synced_at": source.last_synced_at,
            }
        )
    return result


@router.post("/sources", status_code=status.HTTP_201_CREATED)
async def create_source(body: SourceIn, workspace: CurrentWorkspace, session: SessionDep):
    existing = (
        await session.execute(
            select(Source).where(
                Source.workspace_id == workspace.id,
                Source.kind == body.kind,
                Source.name == body.name,
            )
        )
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(status.HTTP_409_CONFLICT, "A source with that name and kind exists")
    source = Source(
        workspace_id=workspace.id,
        kind=body.kind,
        name=body.name.strip(),
        access_scope=body.access_scope,
    )
    session.add(source)
    await session.commit()
    return {"id": str(source.id), "name": source.name, "access_scope": source.access_scope}


@router.patch("/sources/{source_id}")
async def set_source_scope(
    source_id: UUID, body: SourceScopeIn, workspace: CurrentWorkspace, session: SessionDep
):
    source = (
        await session.execute(
            select(Source).where(Source.id == source_id, Source.workspace_id == workspace.id)
        )
    ).scalar_one_or_none()
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found")
    source.access_scope = body.access_scope
    await session.commit()
    return {"id": str(source.id), "access_scope": source.access_scope}


@router.post("/sources/{source_id}/grants", status_code=status.HTTP_201_CREATED)
async def grant_source(
    source_id: UUID, body: GrantIn, workspace: CurrentWorkspace, session: SessionDep
):
    source = (
        await session.execute(
            select(Source).where(Source.id == source_id, Source.workspace_id == workspace.id)
        )
    ).scalar_one_or_none()
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found")
    if await session.get(User, body.user_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    exists = (
        await session.execute(
            select(SourceGrant).where(
                SourceGrant.source_id == source_id, SourceGrant.user_id == body.user_id
            )
        )
    ).scalar_one_or_none()
    if exists is None:
        session.add(SourceGrant(source_id=source_id, user_id=body.user_id))
        await session.commit()
    return {"source_id": str(source_id), "user_id": str(body.user_id)}


@router.delete("/sources/{source_id}/grants/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_source(
    source_id: UUID, user_id: UUID, workspace: CurrentWorkspace, session: SessionDep
):
    await session.execute(
        delete(SourceGrant).where(
            SourceGrant.source_id == source_id, SourceGrant.user_id == user_id
        )
    )
    await session.commit()


@router.get("/settings/models")
async def get_models(workspace: CurrentWorkspace):
    return model_settings_view(workspace)


@router.put("/settings/models")
async def update_models(body: ModelSettingsIn, workspace: CurrentWorkspace, session: SessionDep):
    try:
        stored = validate_model_update(
            body.model_dump(exclude_none=True), embedding_config(workspace)
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    settings = dict(workspace.settings or {})
    models = dict(settings.get("models") or {})
    models.update(stored)
    settings["models"] = models
    workspace.settings = settings
    await session.commit()
    return model_settings_view(workspace)
