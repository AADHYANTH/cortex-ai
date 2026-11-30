"""Service token management REST API (dashboard-facing, session auth)."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import CurrentUser, CurrentWorkspace, SessionDep
from app.models import IntegrationRequestLog, ServiceToken
from app.services.integration_gateway import SCOPES, issue_token, issue_token_rotated

router = APIRouter(prefix="/integrations", tags=["integrations"])


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    client_kind: str = Field(default="generic", pattern="^(jarvis|devforge|generic)$")
    scopes: list[str]
    space_ids: list[str] = []
    rate_limit_per_min: int = Field(default=60, ge=1, le=600)
    ttl_days: int | None = Field(default=30, ge=1, le=365)


def _out(row: ServiceToken) -> dict:
    return {
        "id": str(row.id),
        "name": row.name,
        "client_kind": row.client_kind,
        "prefix": row.prefix,
        "scopes": row.scopes or [],
        "space_ids": row.space_ids or [],
        "rate_limit_per_min": row.rate_limit_per_min,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
        "rotated_from": str(row.rotated_from) if row.rotated_from else None,
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.get("/scopes")
async def list_scopes() -> dict:
    return {"scopes": list(SCOPES)}


@router.post("/tokens", status_code=status.HTTP_201_CREATED)
async def create_token(
    payload: TokenCreate, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> dict:
    raw, row = await issue_token(
        session,
        workspace,
        name=payload.name,
        client_kind=payload.client_kind,
        scopes=payload.scopes,
        space_ids=payload.space_ids,
        rate_limit_per_min=payload.rate_limit_per_min,
        ttl_days=payload.ttl_days,
        created_by=user.id,
    )
    return {"token": raw, "record": _out(row)}


@router.get("/tokens")
async def list_tokens(session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace) -> dict:
    rows = (
        (
            await session.execute(
                select(ServiceToken)
                .where(ServiceToken.workspace_id == workspace.id)
                .order_by(ServiceToken.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return {"tokens": [_out(row) for row in rows]}


@router.delete("/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_token(
    token_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> None:
    row = await session.get(ServiceToken, token_id)
    if row is None or row.workspace_id != workspace.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "token not found")
    from datetime import UTC, datetime

    row.revoked_at = datetime.now(UTC)
    await session.commit()


@router.post("/tokens/{token_id}/rotate", status_code=status.HTTP_201_CREATED)
async def rotate_token(
    token_id: UUID,
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    ttl_days: int | None = Query(default=None, ge=1, le=365),
) -> dict:
    row = await session.get(ServiceToken, token_id)
    if row is None or row.workspace_id != workspace.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "token not found")
    if row.revoked_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "token already revoked")
    raw, new_row = await issue_token_rotated(
        session,
        workspace,
        row,
        name=row.name,
        scopes=row.scopes or [],
        ttl_days=ttl_days or 30,
        rate_limit_per_min=row.rate_limit_per_min,
    )
    return {"token": raw, "record": _out(new_row)}


@router.get("/logs")
async def list_logs(
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    rows = (
        (
            await session.execute(
                select(IntegrationRequestLog)
                .where(IntegrationRequestLog.workspace_id == workspace.id)
                .order_by(IntegrationRequestLog.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return {
        "logs": [
            {
                "id": str(row.id),
                "endpoint": row.endpoint,
                "method": row.method,
                "client_kind": row.client_kind,
                "request_id": row.request_id,
                "trace_id": row.trace_id,
                "duration_ms": row.duration_ms,
                "status_code": row.status_code,
                "error_category": row.error_category,
                "scope_used": row.scope_used,
                "retrieval_metrics": row.retrieval_metrics or {},
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]
    }
