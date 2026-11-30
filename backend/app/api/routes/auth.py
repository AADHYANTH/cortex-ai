from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select

from app.api.deps import CurrentUser, CurrentWorkspace, SessionDep, client_ip, get_token_payload
from app.core.config import get_settings
from app.core.ratelimit import (
    clear_login_failures,
    login_failures,
    record_login_failure,
    throttle,
)
from app.core.security import create_token, decode_token, hash_password, verify_password
from app.models import Source, User, Workspace, WorkspaceMember
from app.schemas import (
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    UserOut,
)
from app.services.security_audit import record_audit
from app.services.session_tokens import is_revoked, revoke

router = APIRouter(prefix="/auth", tags=["auth"])


async def _throttle(request: Request, bucket: str, limit: int) -> None:
    retry_after = await throttle(bucket, client_ip(request) or "unknown", limit, 60)
    if retry_after:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many requests. Retry in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )


async def _user_workspace(session, user: User) -> Workspace:
    owned = (
        await session.execute(select(Workspace).where(Workspace.owner_id == user.id))
    ).scalar_one_or_none()
    if owned:
        return owned
    membership = (
        (
            await session.execute(
                select(WorkspaceMember)
                .where(WorkspaceMember.user_id == user.id)
                .order_by(WorkspaceMember.created_at)
            )
        )
        .scalars()
        .first()
    )
    workspace = await session.get(Workspace, membership.workspace_id) if membership else None
    if workspace is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No workspace membership")
    return workspace


def _user_out(user: User, workspace: Workspace) -> UserOut:
    return UserOut(
        id=user.id,
        email=str(user.email),
        display_name=user.display_name,
        workspace_id=workspace.id,
        workspace_name=workspace.name,
    )


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, request: Request, session: SessionDep):
    settings = get_settings()
    await _throttle(request, "register", settings.rate_limit_auth_per_minute)
    if not settings.allow_registration:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is disabled")
    email = body.email.lower()
    existing = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if existing:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")

    user = User(
        email=email,
        password_hash=hash_password(body.password),
        display_name=body.display_name or email.split("@")[0],
    )
    session.add(user)
    await session.flush()
    workspace = Workspace(name=f"{user.display_name}'s workspace", owner_id=user.id)
    session.add(workspace)
    await session.flush()
    session.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="owner"))
    session.add(
        Source(
            workspace_id=workspace.id,
            kind="upload",
            name="Direct uploads",
            config={"description": "Files uploaded from the dashboard"},
        )
    )
    await record_audit(
        session,
        workspace.id,
        user.id,
        "auth.registered",
        "user",
        str(user.id),
        {},
        client_ip(request),
    )
    await session.commit()
    return TokenResponse(
        access_token=create_token(str(user.id), "access", {"ws": str(workspace.id)}),
        refresh_token=create_token(str(user.id), "refresh"),
    )


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, request: Request, session: SessionDep):
    settings = get_settings()
    await _throttle(request, "login", settings.rate_limit_auth_per_minute)
    email = body.email.lower()
    if await login_failures(email) >= settings.login_max_failures:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many failed sign-in attempts for this account. Try again later.",
            headers={"Retry-After": str(settings.login_lockout_seconds)},
        )
    user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if not user or not verify_password(body.password, user.password_hash):
        locked_for = await record_login_failure(email)
        if user is not None:
            workspace = await _user_workspace(session, user)
            await record_audit(
                session,
                workspace.id,
                user.id,
                "auth.login_failed",
                "user",
                str(user.id),
                {"locked": bool(locked_for)},
                client_ip(request),
            )
            await session.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account disabled")
    await clear_login_failures(email)
    workspace = await _user_workspace(session, user)
    await record_audit(
        session, workspace.id, user.id, "auth.login", "user", str(user.id), {}, client_ip(request)
    )
    await session.commit()
    return TokenResponse(
        access_token=create_token(str(user.id), "access", {"ws": str(workspace.id)}),
        refresh_token=create_token(str(user.id), "refresh"),
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh(body: RefreshRequest, session: SessionDep):
    try:
        payload = decode_token(body.refresh_token, "refresh")
    except ValueError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
    if await is_revoked(session, payload):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Refresh token has been revoked")
    user = await session.get(User, payload["sub"])
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not found")
    workspace = await _user_workspace(session, user)
    await revoke(session, payload, reason="rotation")
    return TokenResponse(
        access_token=create_token(str(user.id), "access", {"ws": str(workspace.id)}),
        refresh_token=create_token(str(user.id), "refresh"),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: SessionDep,
    token: Annotated[dict, Depends(get_token_payload)],
    body: LogoutRequest | None = None,
):
    """Revoke the presented access token, plus the refresh token when supplied."""
    await revoke(session, token, reason="logout")
    if body is not None and body.refresh_token:
        try:
            refresh_payload = decode_token(body.refresh_token, "refresh")
        except ValueError:
            refresh_payload = None
        if refresh_payload and str(refresh_payload.get("sub")) == str(user.id):
            await revoke(session, refresh_payload, reason="logout")
    await record_audit(session, workspace.id, user.id, "auth.logout", "user", str(user.id), {}, "")
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser, workspace: CurrentWorkspace):
    return _user_out(user, workspace)
