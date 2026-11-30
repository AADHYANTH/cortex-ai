"""JWT revocation: logout and refresh rotation.

Revoked ids are stored until the token would have expired anyway, so the table
stays small; ``purge_expired`` is called at startup and by the worker.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import RevokedToken


def _jti(payload: dict[str, Any]) -> uuid.UUID | None:
    raw = payload.get("jti")
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


async def revoke(session: AsyncSession, payload: dict[str, Any], reason: str = "logout") -> bool:
    jti = _jti(payload)
    if jti is None:
        return False
    if await session.get(RevokedToken, jti) is not None:
        return False
    expires = payload.get("exp")
    expires_at = (
        datetime.fromtimestamp(int(expires), tz=UTC)
        if expires
        else datetime.now(UTC).replace(microsecond=0)
    )
    session.add(
        RevokedToken(
            jti=jti,
            user_id=uuid.UUID(str(payload["sub"])),
            token_type=str(payload.get("type", "access")),
            reason=reason,
            expires_at=expires_at,
        )
    )
    await session.commit()
    return True


async def is_revoked(session: AsyncSession, payload: dict[str, Any]) -> bool:
    jti = _jti(payload)
    if jti is None:
        return False
    return await session.get(RevokedToken, jti) is not None


async def purge_expired(session: AsyncSession) -> int:
    result = await session.execute(
        delete(RevokedToken).where(RevokedToken.expires_at < datetime.now(UTC))
    )
    await session.commit()
    return result.rowcount or 0
