"""Access control for retrieval.

Every retrieval path (keyword, vector, hybrid, context assembly, evaluation)
filters documents through :func:`accessible_document_ids`, so a document the
caller may not read can never appear in results, snippets or citations.
"""

from uuid import UUID

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document, Source, SourceGrant, Space, SpaceGrant, Workspace


def accessible_document_ids(user_id: UUID, workspace_id: UUID):
    """Subquery of document ids the user may retrieve.

    Rules, all enforced in SQL so ranking can never surface a forbidden chunk:
    - document is live, indexed and belongs to the workspace;
    - its source (if any) is approved and either workspace-wide or explicitly
      granted to the user;
    - its space (if any) is public or explicitly granted to the user.

    The workspace owner is granted access to restricted spaces and sources in
    the workspace they own (they administer them).
    """
    is_owner = exists(
        select(Workspace.id).where(Workspace.id == workspace_id, Workspace.owner_id == user_id)
    )
    space_ok = or_(
        Document.space_id.is_(None),
        is_owner,
        exists(select(Space.id).where(Space.id == Document.space_id, Space.is_private.is_(False))),
        exists(
            select(SpaceGrant.space_id).where(
                SpaceGrant.space_id == Document.space_id,
                SpaceGrant.user_id == user_id,
            )
        ),
    )
    source_ok = or_(
        Document.source_id.is_(None),
        is_owner,
        exists(
            select(Source.id).where(
                Source.id == Document.source_id,
                Source.is_approved.is_(True),
                Source.deleted_at.is_(None),
                Source.access_scope == "workspace",
            )
        ),
        and_(
            exists(
                select(SourceGrant.source_id).where(
                    SourceGrant.source_id == Document.source_id,
                    SourceGrant.user_id == user_id,
                )
            ),
            exists(
                select(Source.id).where(
                    Source.id == Document.source_id,
                    Source.is_approved.is_(True),
                    Source.deleted_at.is_(None),
                )
            ),
        ),
    )
    return select(Document.id).where(
        Document.workspace_id == workspace_id,
        Document.deleted_at.is_(None),
        Document.status == "ready",
        space_ok,
        source_ok,
    )


async def ensure_default_space(session: AsyncSession, workspace_id: UUID) -> Space:
    space = (
        await session.execute(
            select(Space).where(Space.workspace_id == workspace_id, Space.slug == "general")
        )
    ).scalar_one_or_none()
    if space is None:
        space = Space(
            workspace_id=workspace_id,
            name="General",
            slug="general",
            description="Default space for approved uploads.",
        )
        session.add(space)
        await session.flush()
    return space
