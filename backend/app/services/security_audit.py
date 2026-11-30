from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


async def record_audit(
    session: AsyncSession,
    workspace_id: UUID,
    actor_id: UUID | None,
    action: str,
    resource_type: str,
    resource_id: str = "",
    detail: dict | None = None,
    ip: str = "",
) -> None:
    session.add(
        AuditLog(
            workspace_id=workspace_id,
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            detail=detail or {},
            ip=ip[:64],
        )
    )
    await session.flush()
