"""Async integration tasks: idempotent creation, progress, cancellation and
HMAC-signed webhook delivery with replay protection and HTTPS allowlisting."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import uuid as uuid_mod
from datetime import UTC, datetime
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import encrypt_secret, sign_webhook
from app.models import GithubRepo, IntegrationTask, ServiceToken, Workspace

WEBHOOK_ATTEMPTS = 3
WEBHOOK_BACKOFF_SECONDS = 0.5


class WebhookNotAllowed(ValueError):
    """The webhook URL is not an https URL on a public host."""


def validate_webhook_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise WebhookNotAllowed("webhook URL must be https")
    if parsed.hostname in {"localhost"}:
        raise WebhookNotAllowed("webhook host not allowed")
    try:
        addrinfos = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror:
        return  # unknown host; delivery will fail visibly later
    for info in addrinfos:
        address = ipaddress.ip_address(info[4][0])
        if not address.is_global:
            raise WebhookNotAllowed(f"webhook host {parsed.hostname} is not a public address")


async def create_task(
    session: AsyncSession,
    workspace: Workspace,
    *,
    kind: str,
    idempotency_key: str,
    token_id: uuid_mod.UUID | None = None,
    detail: dict | None = None,
    webhook_url: str = "",
    ref_id: uuid_mod.UUID | None = None,
) -> tuple[IntegrationTask, bool]:
    """Returns (task, created). An existing task with the same idempotency key is
    returned unchanged instead of duplicated."""
    if idempotency_key:
        existing = (
            await session.execute(
                select(IntegrationTask).where(
                    IntegrationTask.workspace_id == workspace.id,
                    IntegrationTask.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing, False
    if webhook_url:
        validate_webhook_url(webhook_url)
    task = IntegrationTask(
        workspace_id=workspace.id,
        token_id=token_id,
        kind=kind,
        idempotency_key=idempotency_key,
        status="queued",
        detail=detail or {},
        webhook_url=webhook_url,
        webhook_secret_encrypted=encrypt_secret(f"whk_{uuid_mod.uuid4().hex}")
        if webhook_url
        else "",
        ref_id=ref_id,
    )
    session.add(task)
    await session.commit()
    await session.refresh(task)
    return task, True


async def request_cancel(
    session: AsyncSession, workspace: Workspace, task_id: uuid_mod.UUID
) -> IntegrationTask | None:
    task = (
        await session.execute(
            select(IntegrationTask).where(
                IntegrationTask.id == task_id, IntegrationTask.workspace_id == workspace.id
            )
        )
    ).scalar_one_or_none()
    if task is None:
        return None
    if task.status in {"queued", "running"}:
        task.cancel_requested = True
        if task.status == "queued":
            task.status = "cancelled"
            task.finished_at = datetime.now(UTC)
        await session.commit()
    return task


async def run_task(session: AsyncSession, task_id: uuid_mod.UUID) -> IntegrationTask | None:
    """Execute a queued task to completion (call from a background worker)."""
    task = await session.get(IntegrationTask, task_id)
    if task is None or task.status != "queued":
        return task
    if task.cancel_requested:
        task.status = "cancelled"
        task.finished_at = datetime.now(UTC)
        await session.commit()
        return task
    task.status = "running"
    task.started_at = datetime.now(UTC)
    await session.commit()
    try:
        if task.kind == "index":
            result = await _run_index(session, task)
        elif task.kind == "research":
            result = await _run_research(session, task)
        else:
            raise ValueError(f"unknown task kind '{task.kind}'")
    except Exception as exc:  # noqa: BLE001 - task failures are data, not crashes
        await session.rollback()
        task = await session.get(IntegrationTask, task_id)
        if task is None:
            raise
        task.status = "failed"
        task.error = str(exc)[:500]
        task.finished_at = datetime.now(UTC)
        await session.commit()
        await deliver_webhook(task)
        return task
    task.status = "succeeded"
    task.result = result
    task.progress = 100
    task.finished_at = datetime.now(UTC)
    await session.commit()
    await deliver_webhook(task)
    return task


async def mark_failed(session: AsyncSession, task_id: uuid_mod.UUID, error: str) -> None:
    task = await session.get(IntegrationTask, task_id)
    if task is None:
        return
    task.status = "failed"
    task.error = error[:500]
    task.finished_at = datetime.now(UTC)
    await session.commit()
    await deliver_webhook(task)


async def sync_research_completion(session: AsyncSession, task_id: uuid_mod.UUID) -> None:
    """Mirror a research run's terminal state onto its integration task."""
    task = await session.get(IntegrationTask, task_id)
    if task is None or task.kind != "research" or task.status not in {"queued", "running"}:
        return
    from app.models import ResearchRun

    run = (
        (
            await session.execute(
                select(ResearchRun)
                .where(ResearchRun.project_id == task.ref_id)
                .order_by(ResearchRun.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if task.ref_id
        else None
    )
    if run is None:
        return
    if run.status in {"succeeded", "failed", "cancelled"}:
        task.status = run.status
        task.progress = 100
        task.result = {"run_id": str(run.id), "run_status": run.status}
        task.finished_at = datetime.now(UTC)
        await session.commit()
        await deliver_webhook(task)


async def _run_index(session: AsyncSession, task: IntegrationTask) -> dict:
    from app.services.repo_index import index_repo

    repo_id = (task.detail or {}).get("repo_id")
    repo = await session.get(GithubRepo, uuid_mod.UUID(str(repo_id)))
    if repo is None or repo.workspace_id != task.workspace_id:
        raise ValueError("repo not found for index task")
    from app.models import GithubConnection

    connection = await session.get(GithubConnection, repo.connection_id)
    workspace = await session.get(Workspace, task.workspace_id)
    if connection is None or workspace is None:
        raise ValueError("connection or workspace missing for index task")
    task.progress = 20
    await session.commit()
    return await index_repo(session, workspace, repo, connection)


async def _run_research(session: AsyncSession, task: IntegrationTask) -> dict:
    from app.models import ResearchProject, ResearchRun
    from app.services.research import runner

    project = await session.get(ResearchProject, task.ref_id) if task.ref_id is not None else None
    if project is None or project.workspace_id != task.workspace_id:
        raise ValueError("research project not found for task")
    run = ResearchRun(
        project_id=project.id,
        workspace_id=task.workspace_id,
        requested_by=project.created_by,
        mode=project.mode,
        template=project.template or "technical_report",
        status="queued",
        plan={},
        checkpoint={},
        stats={},
    )
    session.add(run)
    project.status = "running"
    await session.commit()
    runner.spawn(run.id)
    return {"run_id": str(run.id), "run_status": "queued"}


async def deliver_webhook(task: IntegrationTask) -> None:
    """POST the signed task event; up to WEBHOOK_ATTEMPTS attempts with backoff."""
    if not task.webhook_url:
        return
    secret = ""
    from app.core.crypto import decrypt_secret

    secret = decrypt_secret(task.webhook_secret_encrypted)
    payload = _event_payload(task).encode()
    for attempt in range(WEBHOOK_ATTEMPTS):
        headers = {"Content-Type": "application/json", **sign_webhook(payload, secret)}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(task.webhook_url, content=payload, headers=headers)
            if response.status_code < 300:
                task.webhook_status = "delivered"
                await _commit_task(task)
                return
        except (httpx.HTTPError, OSError):
            pass
        if attempt < WEBHOOK_ATTEMPTS - 1:
            await asyncio.sleep(WEBHOOK_BACKOFF_SECONDS * (2**attempt))
    task.webhook_status = "failed"
    await _commit_task(task)


def _event_payload(task: IntegrationTask) -> str:
    import json

    return json.dumps(
        {
            "event": f"task.{task.status}",
            "task_id": str(task.id),
            "kind": task.kind,
            "status": task.status,
            "progress": task.progress,
            "result": task.result,
            "error": task.error,
        }
    )


async def _commit_task(task: IntegrationTask) -> None:
    session = getattr(task, "_sa_instance_state", None)
    if session is not None:
        object_session = session.session
        if object_session is not None:
            object_session.add(task)
            await object_session.commit()


def verify_task_token(task: IntegrationTask, token: ServiceToken) -> bool:
    return task.token_id is None or task.token_id == token.id
