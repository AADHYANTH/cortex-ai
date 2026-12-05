"""External integration API for service-to-service clients (Jarvis OS, DevForge AI).

Authenticated with scoped service tokens, not user sessions. Every request is
rate-limited, scope-checked and logged with request/trace ids.
"""

from __future__ import annotations

import uuid as uuid_mod
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import SessionDep
from app.core.ratelimit import ai_budget_retry
from app.models import CodeSymbol, Document, IntegrationTask, ResearchProject, ResearchRun
from app.services import integration_tasks as tasks
from app.services import memory as memory_service
from app.services import rag, repo_index
from app.services.integration_gateway import (
    TokenContext,
    allowed_space_ids,
    authenticate_token,
    failure_category,
    log_request,
    require_scope,
    with_request_id,
)
from app.services.retrieval import SearchFilters, citation_payload
from app.services.task_runner import spawn_task

router = APIRouter(tags=["external-api"])


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    space_ids: list[str] = []
    limit: int = Field(default=8, ge=1, le=30)
    mode: str = Field(default="grounded", pattern="^(grounded|balanced|broad)$")


# Public answer modes map to retrieval settings: grounded reranks lexically for
# precise evidence, the others rely on plain hybrid ranking.
_ANSWER_MODES = {
    "grounded": ("hybrid", "lexical"),
    "balanced": ("hybrid", "off"),
    "broad": ("hybrid", "off"),
}


class ResearchIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    space_ids: list[str] = []
    depth: str = Field(default="standard", pattern="^(quick|standard|deep)$")
    idempotency_key: str = Field(default="", max_length=200)
    webhook_url: str = Field(default="", max_length=500)


class TaskOut(BaseModel):
    id: str
    kind: str
    status: str
    progress: int
    detail: dict
    result: dict
    error: str | None
    created_at: object | None = None
    started_at: object | None = None
    finished_at: object | None = None


class MemoryIn(BaseModel):
    content: str = Field(min_length=10, max_length=4000)
    title: str = Field(default="", max_length=300)
    category: str = Field(
        default="explicit", pattern="^(explicit|project|conversation|research|procedural)$"
    )


class CitationLookup(BaseModel):
    document_ids: list[str] = Field(min_length=1, max_length=50)


def _task_out(task: IntegrationTask) -> dict:
    return TaskOut(
        id=str(task.id),
        kind=task.kind,
        status=task.status,
        progress=task.progress,
        detail=task.detail or {},
        result=task.result or {},
        error=task.error,
        created_at=task.created_at,
        started_at=task.started_at,
        finished_at=task.finished_at,
    ).model_dump(mode="json")


async def _context(request: Request, session: SessionDep) -> TokenContext:
    context = await authenticate_token(session, request)
    request_id = request.headers.get("x-request-id") or uuid_mod.uuid4().hex
    trace_id = request.headers.get("x-trace-id") or uuid_mod.uuid4().hex
    with_request_id(context, request_id, trace_id)
    request.state.request_id = request_id
    return context


def _parse_space_ids(raw: list[str]) -> set[UUID]:
    ids: set[UUID] = set()
    for value in raw:
        if not value:
            continue
        try:
            ids.add(UUID(value))
        except ValueError:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"invalid space id: {value}"
            ) from None
    return ids


def _space_filter(context: TokenContext, requested: list[str]) -> SearchFilters:
    """The intersection of requested and token-allowed spaces, never a widening.

    A token restricted to a set of spaces may only ask for those; asking for any
    other space is refused instead of silently falling back to the allowed set.
    """
    requested_ids = _parse_space_ids(requested)
    allowed = allowed_space_ids(context)
    if allowed is None:
        return SearchFilters(space_ids=list(requested_ids)) if requested_ids else SearchFilters()
    allowed_ids = {UUID(str(space)) for space in allowed}
    if not allowed_ids:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "service token has no space access")
    if requested_ids - allowed_ids:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "space is not allowed for this token")
    return SearchFilters(space_ids=list(requested_ids or allowed_ids))


@router.get("/health")
async def external_health(request: Request, session: SessionDep) -> dict:
    context = await _context(request, session)
    try:
        require_scope(context, "search:read")
    except HTTPException as exc:
        context.finish(exc.status_code, failure_category(exc))
        await log_request(session, context)
        raise
    context.finish(200)
    await log_request(session, context)
    return {
        "status": "ok",
        "client": context.token.client_kind,
        "workspace": str(context.workspace.id),
    }


@router.post("/ask")
async def external_ask(payload: AskIn, request: Request, session: SessionDep) -> dict:
    context = await _context(request, session)
    retry_after = await ai_budget_retry(f"token:{context.token.id}")
    if retry_after:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "AI request budget exceeded. Try again shortly.",
            headers={"Retry-After": str(retry_after)},
        )
    status_code, error_category = 200, ""
    try:
        require_scope(context, "ask:read")
        filters = _space_filter(context, payload.space_ids)
        retrieval_mode, rerank = _ANSWER_MODES[payload.mode]
        outcome = await rag.answer(
            session,
            context.workspace,
            context.token.created_by or context.workspace.owner_id,
            payload.question,
            filters=filters,
            mode=retrieval_mode,
            rerank=rerank,
            limit=payload.limit,
        )
        body = {
            "answer": outcome.answer,
            "citations": outcome.citations,
            "mode": outcome.mode,
            "insufficient": outcome.insufficient,
            "note": outcome.note,
            "timings": outcome.timings,
            "request_id": request.state.request_id,
        }
        context.retrieval_metrics.update(
            {
                "mode": outcome.mode,
                "citations": len(outcome.citations),
                "insufficient": outcome.insufficient,
                "timings": outcome.timings,
            }
        )
        return body
    except HTTPException as exc:
        status_code, error_category = exc.status_code, failure_category(exc)
        raise
    finally:
        context.finish(status_code, error_category)
        await log_request(session, context)


@router.post("/research/tasks", status_code=status.HTTP_202_ACCEPTED)
async def create_research_task(payload: ResearchIn, request: Request, session: SessionDep) -> dict:
    context = await _context(request, session)
    retry_after = await ai_budget_retry(f"token:{context.token.id}")
    if retry_after:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "AI request budget exceeded. Try again shortly.",
            headers={"Retry-After": str(retry_after)},
        )
    status_code, error_category = 202, ""
    try:
        require_scope(context, "research:write")
        project = ResearchProject(
            workspace_id=context.workspace.id,
            created_by=context.token.created_by or context.workspace.owner_id,
            title=payload.question.strip()[:120],
            question=payload.question.strip(),
            mode="deep" if payload.depth == "deep" else "standard",
            template="general",
            space_ids=[s for s in payload.space_ids],
            source_ids=[],
            options={"depth": payload.depth, "origin": "integration"},
            status="draft",
        )
        session.add(project)
        await session.flush()
        task, created = await tasks.create_task(
            session,
            context.workspace,
            kind="research",
            idempotency_key=payload.idempotency_key,
            token_id=context.token.id,
            detail={"project_id": str(project.id), "depth": payload.depth},
            webhook_url=payload.webhook_url,
            ref_id=project.id,
        )
        context.space_id = uuid_mod.UUID(payload.space_ids[0]) if payload.space_ids else None
        if created:
            spawn_task(task.id)
        return {
            "task_id": str(task.id),
            "project_id": str(project.id),
            "status": task.status,
            "reused": not created,
        }
    except HTTPException as exc:
        status_code, error_category = exc.status_code, failure_category(exc)
        raise
    finally:
        context.finish(status_code, error_category)
        await log_request(session, context)


@router.get("/tasks/{task_id}")
async def get_task(task_id: UUID, request: Request, session: SessionDep) -> dict:
    context = await _context(request, session)
    status_code, error_category = 200, ""
    try:
        require_scope(context, "tasks:read")
        task = await session.get(IntegrationTask, task_id)
        if task is None or task.workspace_id != context.workspace.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found")
        if not tasks.verify_task_token(task, context.token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "task belongs to another token")
        if task.kind == "research" and task.ref_id:
            run = (
                await session.execute(
                    select(ResearchRun).where(ResearchRun.project_id == task.ref_id).limit(1)
                )
            ).scalar_one_or_none()
            if run is not None:
                out = _task_out(task)
                out["run_id"] = str(run.id)
                out["run_status"] = run.status
                return out
        return _task_out(task)
    except HTTPException as exc:
        status_code, error_category = exc.status_code, failure_category(exc)
        raise
    finally:
        context.finish(status_code, error_category)
        await log_request(session, context)


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: UUID, request: Request, session: SessionDep) -> dict:
    context = await _context(request, session)
    status_code, error_category = 200, ""
    try:
        require_scope(context, "tasks:write")
        task = await tasks.request_cancel(session, context.workspace, task_id)
        if task is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found")
        return {
            "task_id": str(task.id),
            "status": task.status,
            "cancel_requested": task.cancel_requested,
        }
    except HTTPException as exc:
        status_code, error_category = exc.status_code, failure_category(exc)
        raise
    finally:
        context.finish(status_code, error_category)
        await log_request(session, context)


@router.get("/tasks")
async def list_tasks(
    request: Request,
    session: SessionDep,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict:
    context = await _context(request, session)
    status_code, error_category = 200, ""
    try:
        require_scope(context, "tasks:read")
        statement = (
            select(IntegrationTask)
            .where(IntegrationTask.workspace_id == context.workspace.id)
            .order_by(IntegrationTask.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if status_filter:
            statement = statement.where(IntegrationTask.status == status_filter)
        rows = (await session.execute(statement)).scalars().all()
        return {"tasks": [_task_out(row) for row in rows]}
    except HTTPException as exc:
        status_code, error_category = exc.status_code, failure_category(exc)
        raise
    finally:
        context.finish(status_code, error_category)
        await log_request(session, context)


@router.post("/search")
async def external_search(payload: dict, request: Request, session: SessionDep) -> dict:
    """Hybrid knowledge search; code results carry repo/commit/path/line refs."""
    context = await _context(request, session)
    status_code, error_category = 200, ""
    try:
        require_scope(context, "search:read")
        query = str(payload.get("query", "")).strip()
        if not query:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "query is required")
        limit = min(int(payload.get("limit", 10)), 30)
        filters = _space_filter(context, [str(s) for s in payload.get("space_ids", [])])
        from app.services.retrieval import search as search_one

        result = await search_one(
            session,
            context.workspace.id,
            context.token.created_by or context.workspace.owner_id,
            query,
            filters,
            limit,
            str(payload.get("mode", "hybrid")),
        )
        hits = []
        for chunk in result.results:
            meta = getattr(chunk, "metadata", {}) or {}
            hits.append(
                {
                    "text": chunk.content,
                    "score": round(chunk.score, 4),
                    "citation": citation_payload(chunk, len(hits) + 1),
                    "code_ref": {
                        "repo": meta.get("repo", ""),
                        "branch": meta.get("branch", ""),
                        "commit": meta.get("commit", ""),
                        "path": meta.get("path", ""),
                        "line_start": meta.get("line_start"),
                        "line_end": meta.get("line_end"),
                    }
                    if meta.get("repo")
                    else None,
                    "treat_as_data": True,
                }
            )
        body = {"query": query, "results": hits, "request_id": request.state.request_id}
        context.retrieval_metrics.update(
            {"hits": len(hits), "mode": str(payload.get("mode", "hybrid"))}
        )
        return body
    except HTTPException as exc:
        status_code, error_category = exc.status_code, failure_category(exc)
        raise
    finally:
        context.finish(status_code, error_category)
        await log_request(session, context)


@router.get("/memory/search")
async def memory_search(
    request: Request,
    session: SessionDep,
    q: str = Query(min_length=1, max_length=300),
    limit: int = Query(default=10, ge=1, le=50),
) -> dict:
    context = await _context(request, session)
    status_code, error_category = 200, ""
    try:
        require_scope(context, "memory:read")
        rows = await memory_service.search_workspace(session, context.workspace.id, q, limit=limit)
        context.retrieval_metrics.update({"hits": len(rows)})
        return {
            "memories": [
                {
                    "id": str(row.id),
                    "title": row.title,
                    "content": row.content,
                    "category": row.category,
                    "confidence": row.confidence,
                    "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                }
                for row in rows
            ],
            "request_id": request.state.request_id,
        }
    except HTTPException as exc:
        status_code, error_category = exc.status_code, failure_category(exc)
        raise
    finally:
        context.finish(status_code, error_category)
        await log_request(session, context)


@router.post("/memory", status_code=status.HTTP_201_CREATED)
async def memory_create(payload: MemoryIn, request: Request, session: SessionDep) -> dict:
    """Approved memory creation: sensitive content is rejected, never silently stored."""
    context = await _context(request, session)
    status_code, error_category = 201, ""
    try:
        require_scope(context, "memory:write")
        candidate = memory_service.Candidate(
            content=payload.content,
            title=payload.title,
            category=payload.category,
            origin="explicit",
        )
        record, conflict, rejection = await memory_service.record_memory(
            session,
            context.workspace.id,
            candidate,
            actor_id=context.token.created_by or context.workspace.owner_id,
        )
        if record is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                rejection or "memory rejected by the ingest policy",
            )
        return {
            "id": str(record.id),
            "title": record.title,
            "category": record.category,
            "conflict": str(conflict.id) if conflict else None,
            "request_id": request.state.request_id,
        }
    except memory_service.SensitiveContentError as exc:
        status_code, error_category = 422, "sensitive_content"
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"rejected by sensitivity policy: {exc}",
        ) from exc
    except HTTPException as exc:
        status_code, error_category = exc.status_code, failure_category(exc)
        raise
    finally:
        context.finish(status_code, error_category)
        await log_request(session, context)


@router.post("/code/context")
async def code_context(payload: dict, request: Request, session: SessionDep) -> dict:
    """DevForge: repo architecture context — symbols plus an import sketch.

    Retrieved content is returned as data (``treat_as_data``); it is never an
    instruction channel, guarding the pipeline against prompt injection.
    """
    context = await _context(request, session)
    status_code, error_category = 200, ""
    try:
        require_scope(context, "code:read")
        query = str(payload.get("query", "")).strip()
        repo = payload.get("repo") or None
        limit = min(int(payload.get("limit", 20)), 60)
        symbols = await repo_index.search_symbols(
            session, context.workspace.id, query, repo=repo, limit=limit
        )
        from sqlalchemy import func

        lang_rows = (
            await session.execute(
                select(CodeSymbol.language, func.count())
                .where(CodeSymbol.workspace_id == context.workspace.id)
                .group_by(CodeSymbol.language)
            )
        ).all()
        imports_rows = (
            await session.execute(
                select(CodeSymbol.imports)
                .where(CodeSymbol.workspace_id == context.workspace.id)
                .limit(400)
            )
        ).scalars()
        import_counts: dict[str, int] = {}
        for import_list in imports_rows:
            for module in import_list or []:
                import_counts[module] = import_counts.get(module, 0) + 1
        top_imports = sorted(import_counts.items(), key=lambda kv: -kv[1])[:12]
        context.retrieval_metrics.update({"symbols": len(symbols)})
        return {
            "query": query,
            "symbols": [
                {
                    "repo": row.repo,
                    "branch": row.branch,
                    "commit": row.commit,
                    "path": row.path,
                    "name": row.name,
                    "kind": row.kind,
                    "line_start": row.line_start,
                    "line_end": row.line_end,
                    "signature": row.signature,
                    "language": row.language,
                }
                for row in symbols
            ],
            "architecture": {
                "languages": {lang or "unknown": int(count) for lang, count in lang_rows},
                "top_imports": [
                    {"module": module, "count": count} for module, count in top_imports
                ],
            },
            "treat_as_data": True,
            "request_id": request.state.request_id,
        }
    except HTTPException as exc:
        status_code, error_category = exc.status_code, failure_category(exc)
        raise
    finally:
        context.finish(status_code, error_category)
        await log_request(session, context)


@router.post("/citations/lookup")
async def citation_lookup(payload: CitationLookup, request: Request, session: SessionDep) -> dict:
    """Resolve document ids (from ask/search citations) into full citation payloads."""
    context = await _context(request, session)
    status_code, error_category = 200, ""
    try:
        require_scope(context, "search:read")
        allowed = allowed_space_ids(context)
        citations: list[dict] = []
        for document_id in payload.document_ids:
            try:
                doc_uuid = uuid_mod.UUID(document_id)
            except ValueError:
                continue
            document = await session.get(Document, doc_uuid)
            if (
                document is None
                or document.workspace_id != context.workspace.id
                or document.deleted_at is not None
            ):
                continue
            if allowed is not None and document.space_id not in allowed:
                continue
            citations.append(
                {
                    "document_id": str(document.id),
                    "title": document.title,
                    "original_filename": document.original_filename,
                    "content_hash": document.content_hash,
                    "space_id": str(document.space_id) if document.space_id else None,
                    "created_at": document.created_at.isoformat() if document.created_at else None,
                }
            )
        context.retrieval_metrics.update({"citations": len(citations)})
        return {"citations": citations, "request_id": request.state.request_id}
    except HTTPException as exc:
        status_code, error_category = exc.status_code, failure_category(exc)
        raise
    finally:
        context.finish(status_code, error_category)
        await log_request(session, context)
