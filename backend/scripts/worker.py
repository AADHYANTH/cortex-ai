"""Cortex background worker.

Executes queued sync jobs and research runs, keeps the processed-jobs housekeeping
running and writes a heartbeat that ``/readyz`` checks. Run one replica per
deployment: jobs are claimed in-process, so the API and the worker must not both
execute (that is what ``WORKER_EXTERNAL`` guarantees).

    python scripts/worker.py              # run
    python scripts/worker.py --healthcheck # exit 0 when the heartbeat is fresh

SIGTERM cancels in-flight jobs, which record their status as cancelled so the
next start re-queues them through the normal recovery path.
"""

import argparse
import asyncio
import logging
import os
import signal
import socket
import sys
import time
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402
from app.core.heartbeat import read_heartbeat_age, write_heartbeat  # noqa: E402
from app.core.logging_config import configure_logging  # noqa: E402
from app.core.metrics import incr  # noqa: E402
from app.models import ResearchRun, SyncJob  # noqa: E402
from app.services import session_tokens, sync_runner  # noqa: E402
from app.services.research import runner as research_runner  # noqa: E402
from app.services.research.runner import ACTIVE_STATUSES  # noqa: E402

logger = logging.getLogger("cortex.worker")
POLL_SECONDS = 2.0
HOUSEKEEPING_SECONDS = 300.0


async def _queued_sync_jobs() -> list[UUID]:
    async with SessionLocal() as session:
        rows = (
            (await session.execute(select(SyncJob.id).where(SyncJob.status == "queued")))
            .scalars()
            .all()
        )
    return list(rows)


async def _active_runs() -> list[UUID]:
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
    return list(rows)


async def _dispatch_once() -> int:
    dispatched = 0
    for job_id in await _queued_sync_jobs():
        if sync_runner.spawn(job_id):
            incr("jobs_started_total", kind="sync")
            dispatched += 1
    for run_id in await _active_runs():
        if research_runner.spawn(run_id):
            incr("jobs_started_total", kind="research")
            dispatched += 1
    return dispatched


async def _housekeeping() -> None:
    try:
        async with SessionLocal() as session:
            purged = await session_tokens.purge_expired(session)
        if purged:
            logger.info("purged expired token revocations", extra={"count": purged})
    except Exception:  # noqa: BLE001 - housekeeping must not stop the worker
        logger.warning("housekeeping failed", exc_info=True)


async def run() -> None:
    settings = get_settings()
    sync_runner.set_enqueue_only(False)
    research_runner.set_enqueue_only(False)
    worker_id = f"{socket.gethostname()}-{os.getpid()}"
    stop = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    logger.info("worker starting", extra={"worker_id": worker_id})
    try:
        recovered = await research_runner.recover_runs()
        recovered += await sync_runner.recover_jobs()
        logger.info("startup recovery complete", extra={"recovered": recovered})
    except Exception:  # noqa: BLE001 - the database may still be migrating
        logger.warning("startup recovery skipped", exc_info=True)

    last_housekeeping = 0.0
    try:
        while not stop.is_set():
            try:
                await write_heartbeat(worker_id)
                await _dispatch_once()
            except Exception:  # noqa: BLE001 - keep polling through transient errors
                logger.warning("dispatch cycle failed", exc_info=True)
            if time.monotonic() - last_housekeeping >= HOUSEKEEPING_SECONDS:
                await _housekeeping()
                last_housekeeping = time.monotonic()
            try:
                await asyncio.wait_for(stop.wait(), timeout=POLL_SECONDS)
            except TimeoutError:
                continue
    finally:
        started = time.perf_counter()
        research_runner.shutdown()
        sync_runner.shutdown()
        logger.info(
            "worker stopped",
            extra={
                "worker_id": worker_id,
                "shutdown_seconds": round(time.perf_counter() - started, 3),
                "heartbeat_seconds_setting": settings.worker_heartbeat_seconds,
            },
        )


def healthcheck() -> int:
    async def _check() -> int:
        age = await read_heartbeat_age()
        if age is None:
            print("worker heartbeat missing")
            return 1
        limit = get_settings().worker_heartbeat_seconds * 3
        print(f"worker heartbeat age {age:.1f}s (limit {limit}s)")
        return 0 if age <= limit else 1

    return asyncio.run(_check())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Cortex background worker")
    parser.add_argument("--healthcheck", action="store_true")
    args = parser.parse_args()
    if args.healthcheck:
        raise SystemExit(healthcheck())
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    asyncio.run(run())
