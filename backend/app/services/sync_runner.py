"""Background execution of sync jobs: locks, retries, cancellation, history.

Jobs run as asyncio tasks like research runs. A per-source asyncio lock makes
concurrent syncs of one source impossible; retries back off; cancellation is
cooperative via ``SyncJob.cancel_requested``.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from uuid import UUID

from app.core.db import SessionLocal
from app.models import DeletionTombstone, SyncJob, SyncSource, Workspace
from app.services.sync import SyncError, run_sync

logger = logging.getLogger("cortex.sync")

_tasks: dict[str, asyncio.Task] = {}
_locks: dict[str, asyncio.Lock] = {}
_BACKOFF = (5, 30, 120)
_enqueue_only = False


def set_enqueue_only(value: bool) -> None:
    """API role only enqueues when a separate worker process executes jobs."""
    global _enqueue_only
    _enqueue_only = value


def _lock_for(source_id: UUID) -> asyncio.Lock:
    return _locks.setdefault(str(source_id), asyncio.Lock())


async def request_cancel(job_id: UUID) -> bool:
    """Flag a job for cancellation; the runner checks between items."""
    async with SessionLocal() as session:
        job = await session.get(SyncJob, job_id)
        if job is None or job.status not in ("queued", "running"):
            return False
        job.cancel_requested = True
        if job.status == "queued":
            job.status = "cancelled"
            job.finished_at = datetime.now(UTC)
        await session.commit()
    if job.status == "cancelled":
        task = _tasks.pop(str(job_id), None)
        if task:
            task.cancel()
    return True


def spawn(job_id: UUID) -> bool:
    if _enqueue_only:
        return False
    key = str(job_id)
    current = _tasks.get(key)
    if current and not current.done():
        return False
    task = asyncio.create_task(_execute(key), name=f"sync-{key[:8]}")
    _tasks[key] = task

    def _done(finished: asyncio.Task) -> None:
        _tasks.pop(key, None)
        if finished.cancelled():
            return
        error = finished.exception()
        if error is not None:
            logger.exception("sync job %s crashed", key, exc_info=error)

    task.add_done_callback(_done)
    return True


async def _execute(key: str) -> None:
    try:
        await _run_with_retries(UUID(key))
    except asyncio.CancelledError:
        async with SessionLocal() as session:
            job = await session.get(SyncJob, UUID(key))
            if job and job.status in ("queued", "running"):
                job.status = "cancelled"
                job.finished_at = datetime.now(UTC)
                await session.commit()
        raise


async def _run_with_retries(job_id: UUID) -> None:
    async with SessionLocal() as session:
        job = await session.get(SyncJob, job_id)
        if job is None:
            return
        source_id = job.source_id

    lock = _lock_for(source_id)
    async with lock:
        async with SessionLocal() as session:
            job = await session.get(SyncJob, job_id)
            if job is None or job.status not in ("queued", "running"):
                return
            job.status = "running"
            job.started_at = datetime.now(UTC)
            await session.commit()

            source = await session.get(SyncSource, job.source_id)
            workspace = await session.get(Workspace, job.workspace_id)
            if source is None or workspace is None:
                job.status = "failed"
                job.error = "source or workspace missing"
                job.finished_at = datetime.now(UTC)
                await session.commit()
                return

            try:
                stats = await run_sync(session, workspace, source, job)
            except SyncError as exc:
                # Connector setup problems are permanent: retrying cannot fix
                # a missing folder or an unreachable repository.
                job.attempt += 1
                job.status = "failed"
                job.error = str(exc)[:1000]
                job.finished_at = datetime.now(UTC)
                source.status = "error"
                source.status_detail = str(exc)[:400]
                await session.commit()
                return
            except Exception as exc:
                job.attempt += 1
                retry = job.attempt < job.max_attempts and not job.cancel_requested
                job.error = str(exc)[:1000]
                job.status = "queued" if retry else "failed"
                job.finished_at = None if retry else datetime.now(UTC)
                await session.commit()
                if retry:
                    delay = _BACKOFF[min(job.attempt - 1, len(_BACKOFF) - 1)]
                    await asyncio.sleep(delay)
                    await _run_with_retries(job_id)
                return

            job.status = "succeeded" if not stats.get("cancelled") else "cancelled"
            job.detail = stats
            job.progress = 100
            job.attempt += 1
            job.finished_at = datetime.now(UTC)
            await session.commit()


async def recover_jobs() -> int:
    """Re-queue jobs that were mid-flight when the process stopped, unless a
    tombstone says their source was deleted meanwhile."""
    async with SessionLocal() as session:
        rows = (
            (await session.execute(SyncJob.__table__.select().where(SyncJob.status == "running")))
            .mappings()
            .all()
        )
        requeued = 0
        for row in rows:
            tomb = (
                await session.execute(
                    DeletionTombstone.__table__.select().where(
                        DeletionTombstone.resource_type == "sync_source",
                        DeletionTombstone.resource_id == row["source_id"],
                    )
                )
            ).first()
            job = await session.get(SyncJob, row["id"])
            if job is None:
                continue
            if tomb is not None:
                job.status = "cancelled"
                job.error = "source deleted"
            else:
                job.status = "queued"
                requeued += 1
                spawn(job.id)
            job.finished_at = job.finished_at or datetime.now(UTC)
        await session.commit()
    return requeued


def shutdown() -> None:
    for task in list(_tasks.values()):
        task.cancel()
    _tasks.clear()


__all__ = ["recover_jobs", "request_cancel", "shutdown", "spawn"]
