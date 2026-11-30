"""Service-to-service token gateway: issuance, scopes, rate limits, request logs."""

from __future__ import annotations

import hashlib
import secrets
import time
import uuid as uuid_mod
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IntegrationRequestLog, ServiceToken, Workspace

SCOPES: tuple[str, ...] = (
    "search:read",
    "ask:read",
    "memory:read",
    "memory:write",
    "research:read",
    "research:write",
    "code:read",
    "tasks:read",
    "tasks:write",
    "webhooks:write",
)

TOKEN_PREFIX = "ctx_"

CATEGORY_BY_STATUS = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    413: "payload_too_large",
    422: "validation_error",
    429: "rate_limited",
}


def failure_category(exc: HTTPException) -> str:
    """Short, stable label stored in ``integration_request_logs.error_category``.

    The exception detail is a human message and can exceed the column width, so
    it is never written there directly.
    """
    return CATEGORY_BY_STATUS.get(exc.status_code, f"http_{exc.status_code}")


@dataclass
class TokenContext:
    token: ServiceToken
    workspace: Workspace
    started_at: float
    endpoint: str = ""
    method: str = "GET"
    status_code: int = 0
    error_category: str = ""
    scope_used: str = ""
    space_id: uuid_mod.UUID | None = None
    retrieval_metrics: dict = field(default_factory=dict)

    def finish(self, status_code: int, error_category: str = "", scope_used: str = "") -> None:
        self.status_code = status_code
        self.error_category = error_category[:40]
        if scope_used:
            self.scope_used = scope_used


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


async def issue_token(
    session: AsyncSession,
    workspace: Workspace,
    *,
    name: str,
    client_kind: str = "generic",
    scopes: list[str],
    space_ids: list[str] | None = None,
    rate_limit_per_min: int = 60,
    ttl_days: int | None = 30,
    created_by: uuid_mod.UUID | None = None,
    rotated_from: uuid_mod.UUID | None = None,
) -> tuple[str, ServiceToken]:
    unknown = [s for s in scopes if s not in SCOPES]
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"unknown scopes: {', '.join(unknown)}"
        )
    raw = f"{TOKEN_PREFIX}{client_kind}_{secrets.token_urlsafe(32)}"
    row = ServiceToken(
        workspace_id=workspace.id,
        name=name,
        client_kind=client_kind,
        prefix=raw[:14],
        token_hash=_hash(raw),
        scopes=scopes,
        space_ids=space_ids or [],
        rate_limit_per_min=max(1, rate_limit_per_min),
        expires_at=datetime.now(UTC) + timedelta(days=ttl_days) if ttl_days else None,
        created_by=created_by,
        rotated_from=rotated_from,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return raw, row


def _rate_limit_key(token_id: uuid_mod.UUID) -> list[float]:
    global _RATE_BUCKETS
    return _RATE_BUCKETS.setdefault(token_id, [])


_RATE_BUCKETS: dict[uuid_mod.UUID, list[float]] = {}


def _check_rate_limit(token: ServiceToken) -> None:
    window = 60.0
    now = time.monotonic()
    hits = _rate_limit_key(token.id)
    while hits and now - hits[0] > window:
        hits.pop(0)
    if len(hits) >= token.rate_limit_per_min:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"rate limit of {token.rate_limit_per_min} requests/minute exceeded",
        )
    hits.append(now)


async def authenticate_token(session: AsyncSession, request: Request) -> TokenContext:
    authorization = request.headers.get("authorization", "")
    if not authorization.startswith("Bearer "):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "missing bearer token; pass a service token as 'Authorization: Bearer ctx_...'",
        )
    raw = authorization.removeprefix("Bearer ").strip()
    digest = _hash(raw)
    row = (
        await session.execute(select(ServiceToken).where(ServiceToken.token_hash == digest))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid service token")
    if row.revoked_at is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "service token revoked")
    if row.expires_at is not None and row.expires_at < datetime.now(UTC):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "service token expired")
    workspace = await session.get(Workspace, row.workspace_id)
    if workspace is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "workspace no longer exists")
    _check_rate_limit(row)
    row.last_used_at = datetime.now(UTC)
    await session.commit()
    return TokenContext(
        token=row,
        workspace=workspace,
        started_at=time.monotonic(),
        endpoint=request.url.path,
        method=request.method,
        retrieval_metrics={},
    )


def require_scope(context: TokenContext, scope: str) -> None:
    if scope not in context.token.scopes:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"token lacks required scope '{scope}'")
    context.scope_used = scope


def allowed_space_ids(context: TokenContext) -> list[uuid_mod.UUID] | None:
    """None means all spaces; a token may be narrowed to specific spaces."""
    if not context.token.space_ids:
        return None
    return [uuid_mod.UUID(s) for s in context.token.space_ids]


async def log_request(session: AsyncSession, context: TokenContext) -> None:
    session.add(
        IntegrationRequestLog(
            workspace_id=context.workspace.id,
            token_id=context.token.id,
            client_kind=context.token.client_kind,
            endpoint=context.endpoint,
            method=context.method,
            request_id=request_id_of(context),
            trace_id=context.retrieval_metrics.get("trace_id", ""),
            duration_ms=int((time.monotonic() - context.started_at) * 1000),
            status_code=context.status_code,
            error_category=context.error_category,
            scope_used=context.scope_used,
            space_id=context.space_id,
            retrieval_metrics=context.retrieval_metrics,
        )
    )
    await session.commit()


def request_id_of(context: TokenContext) -> str:
    return getattr(context, "_request_id", "") or ""


def with_request_id(context: TokenContext, request_id: str, trace_id: str) -> None:
    context._request_id = request_id  # noqa: SLF001 - internal marker attribute
    context.retrieval_metrics["trace_id"] = trace_id


async def issue_token_rotated(
    session: AsyncSession,
    workspace: Workspace,
    old: ServiceToken,
    *,
    name: str,
    scopes: list[str],
    ttl_days: int | None = 30,
    rate_limit_per_min: int = 60,
) -> tuple[str, ServiceToken]:
    raw, row = await issue_token(
        session,
        workspace,
        name=name,
        client_kind=old.client_kind,
        scopes=scopes,
        space_ids=old.space_ids,
        rate_limit_per_min=rate_limit_per_min,
        ttl_days=ttl_days,
        created_by=old.created_by,
        rotated_from=old.id,
    )
    old.revoked_at = datetime.now(UTC)
    await session.commit()
    return raw, row
