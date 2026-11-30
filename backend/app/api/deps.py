from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import decode_token
from app.models import User, Workspace, WorkspaceMember
from app.services.session_tokens import is_revoked

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_token_payload(
    session: SessionDep, authorization: Annotated[str | None, Header()] = None
) -> dict:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    try:
        payload = decode_token(token)
    except ValueError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
    if await is_revoked(session, payload):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token has been revoked")
    return payload


async def get_current_user(
    session: SessionDep, payload: Annotated[dict, Depends(get_token_payload)]
) -> User:
    user = await session.get(User, payload["sub"])
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not found or disabled")
    return user


async def get_workspace(
    session: SessionDep,
    user: Annotated[User, Depends(get_current_user)],
    authorization: Annotated[str | None, Header()] = None,
) -> Workspace:
    memberships = (
        (await session.execute(select(WorkspaceMember).where(WorkspaceMember.user_id == user.id)))
        .scalars()
        .all()
    )
    preferred: str | None = None
    if authorization and authorization.lower().startswith("bearer "):
        try:
            preferred = decode_token(authorization.split(" ", 1)[1].strip()).get("ws")
        except ValueError:
            preferred = None
    chosen = None
    if preferred:
        chosen = next((m for m in memberships if str(m.workspace_id) == str(preferred)), None)
    if chosen is None:
        chosen = next((m for m in memberships if m.role == "owner"), None)
    if chosen is None and memberships:
        chosen = memberships[0]
    workspace = await session.get(Workspace, chosen.workspace_id) if chosen else None
    if workspace is None:
        workspace = (
            await session.execute(select(Workspace).where(Workspace.owner_id == user.id))
        ).scalar_one_or_none()
    if not workspace:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")
    return workspace


CurrentUser = Annotated[User, Depends(get_current_user)]
CurrentWorkspace = Annotated[Workspace, Depends(get_workspace)]


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else ""
