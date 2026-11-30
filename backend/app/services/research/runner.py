"""Background execution of research runs, with restart recovery."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from uuid import UUID

from sqlalchemy import select

from app.core.db import SessionLocal
from app.models import ResearchRun
from app.services.research.engine import ResearchEngine
from app.services.research.model import ResearchModel

logger = logging.getLogger("cortex.research")

_tasks: dict[str, asyncio.Task] = {}

ACTIVE_STATUSES = ("queued", "running")
_enqueue_only = False


def set_enqueue_only(value: bool) -> None:
    """API role only enqueues when a separate worker process executes jobs."""
    global _enqueue_only
    _enqueue_only = value


def is_active(run_id: UUID | str) -> bool:
    task = _tasks.get(str(run_id))
    return bool(task and not task.done())


def spawn(run_id: UUID, *, model: ResearchModel | None = None) -> bool:
    """Start (or join) the background task for a run."""
    if _enqueue_only:
        return False
    key = str(run_id)
    current = _tasks.get(key)
    if current and not current.done():
        return False
    task = asyncio.create_task(_execute(key, run_id, model), name=f"research-{key[:8]}")
    _tasks[key] = task

    def _done(finished: asyncio.Task) -> None:
        _tasks.pop(key, None)
        if finished.cancelled():
            return
        error = finished.exception()
        if error is not None:
            logger.exception("research run %s crashed", key, exc_info=error)

    task.add_done_callback(_done)
    return True


async def wait_for(run_id: UUID | str, timeout: float = 300.0) -> None:
    task = _tasks.get(str(run_id))
    if task:
        await asyncio.wait_for(asyncio.shield(task), timeout=timeout)


async def _execute(key: str, run_id: UUID, model: ResearchModel | None) -> None:
    try:
        await ResearchEngine(SessionLocal, model or ResearchModel()).execute(run_id)
    except asyncio.CancelledError:
        raise
    except Exception:  # pragma: no cover - defensive: execute() records stage errors
        logger.exception("research run %s failed outside a stage", key)
        async with SessionLocal() as session:
            run = await session.get(ResearchRun, run_id)
            if run and run.status not in {"completed", "cancelled"}:
                run.status = "failed"
                await session.commit()


async def recover_runs() -> int:
    """Resume runs that were mid-flight when the process stopped."""
    async with SessionLocal() as session:
        rows = (
            (
                await session.execute(
                    select(ResearchRun.id).where(ResearchRun.status.in_(ACTIVE_STATUSES))
                )
            )
            .scalars()
            .all()
        )
    for run_id in rows:
        spawn(run_id)
    if rows:
        logger.info("recovered %d research run(s)", len(rows))
    return len(rows)


async def drain(timeout: float = 30.0) -> None:
    """Cancel in-flight runs and wait for their sessions to close."""
    pending = [task for task in _tasks.values() if not task.done()]
    for task in pending:
        task.cancel()
    for task in pending:
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
    _tasks.clear()


def shutdown() -> None:
    for task in list(_tasks.values()):
        task.cancel()
    _tasks.clear()


__all__ = [
    "ACTIVE_STATUSES",
    "drain",
    "is_active",
    "recover_runs",
    "shutdown",
    "spawn",
    "wait_for",
]
