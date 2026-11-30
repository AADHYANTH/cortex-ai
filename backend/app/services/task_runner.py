"""Task runner for async integration tasks (in-process background workers)."""

from __future__ import annotations

import asyncio
import contextlib
import uuid as uuid_mod

from app.core.db import SessionLocal
from app.services import integration_tasks as tasks

_workers: set[asyncio.Task] = set()


def spawn_task(task_id: uuid_mod.UUID) -> None:
    async def _run() -> None:
        async with SessionLocal() as session:
            await tasks.run_task(session, task_id)

    worker = asyncio.get_running_loop().create_task(_run())
    _workers.add(worker)
    worker.add_done_callback(_workers.discard)


async def drain_tasks(timeout: float = 30.0) -> None:
    """Stop in-flight background tasks so shutdown or a table reset never races them.

    Workers still running after ``timeout`` are cancelled; either way the event
    loop is left with no live task touching the database.
    """
    pending = set(_workers)
    if not pending:
        return
    _, still_running = await asyncio.wait(pending, timeout=timeout)
    for worker in still_running:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker
    _workers.difference_update(pending)
