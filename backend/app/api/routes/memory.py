from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.api.deps import CurrentWorkspace, SessionDep
from app.models import MemoryItem
from app.schemas import MemoryIn, MemoryOut

router = APIRouter(prefix="/memory", tags=["memory"])


@router.get("", response_model=list[MemoryOut])
async def list_memory(workspace: CurrentWorkspace, session: SessionDep):
    rows = (
        (
            await session.execute(
                select(MemoryItem)
                .where(MemoryItem.workspace_id == workspace.id, MemoryItem.is_active.is_(True))
                .order_by(MemoryItem.created_at.desc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    return [
        MemoryOut(id=m.id, content=m.content, is_active=m.is_active, created_at=m.created_at)
        for m in rows
    ]


@router.post("", response_model=MemoryOut, status_code=status.HTTP_201_CREATED)
async def add_memory(body: MemoryIn, workspace: CurrentWorkspace, session: SessionDep):
    item = MemoryItem(workspace_id=workspace.id, content=body.content.strip())
    session.add(item)
    await session.commit()
    await session.refresh(item)
    return MemoryOut(
        id=item.id, content=item.content, is_active=item.is_active, created_at=item.created_at
    )


@router.delete("/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def forget_memory(memory_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    item = (
        await session.execute(
            select(MemoryItem).where(
                MemoryItem.id == memory_id, MemoryItem.workspace_id == workspace.id
            )
        )
    ).scalar_one_or_none()
    if not item:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Memory item not found")
    await session.delete(item)
    await session.commit()
