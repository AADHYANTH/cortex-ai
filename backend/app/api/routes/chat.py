import json
import logging
import time
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select

from app.api.deps import AIBudget, CurrentUser, CurrentWorkspace, SessionDep, client_ip
from app.models import Conversation, Message
from app.schemas import (
    ChatRequest,
    ChatResponse,
    CitationOut,
    ConversationOut,
    MessageOut,
)
from app.services import rag
from app.services.retrieval import SearchFilters
from app.services.security_audit import record_audit

router = APIRouter(tags=["chat"])
log = logging.getLogger("cortex.chat")


async def _resolve_conversation(session, workspace, user, body: ChatRequest) -> Conversation:
    if body.conversation_id:
        conversation = (
            await session.execute(
                select(Conversation).where(
                    Conversation.id == body.conversation_id,
                    Conversation.workspace_id == workspace.id,
                )
            )
        ).scalar_one_or_none()
        if not conversation:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
        return conversation
    title = body.question.strip().replace("\n", " ")[:120]
    conversation = Conversation(
        workspace_id=workspace.id, user_id=user.id, title=title or "New conversation"
    )
    session.add(conversation)
    await session.flush()
    return conversation


def _filters(body: ChatRequest) -> SearchFilters:
    return SearchFilters(**(body.filters.model_dump() if body.filters else {}))


def _citations(payload: list[dict]) -> list[CitationOut]:
    return [
        CitationOut(
            marker=c["marker"],
            chunk_id=c["chunk_id"],
            document_id=c["document_id"],
            document_title=c["document_title"],
            heading_path=c.get("heading_path", ""),
            page=c.get("page"),
            page_to=c.get("page_to"),
            line_from=c.get("line_from"),
            line_to=c.get("line_to"),
            snippet=c.get("snippet", ""),
            score=c.get("score", 0.0),
        )
        for c in payload
    ]


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(workspace: CurrentWorkspace, session: SessionDep):
    rows = (
        (
            await session.execute(
                select(Conversation)
                .where(Conversation.workspace_id == workspace.id)
                .order_by(Conversation.updated_at.desc())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    return [
        ConversationOut(id=c.id, title=c.title, created_at=c.created_at, updated_at=c.updated_at)
        for c in rows
    ]


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
async def conversation_messages(
    conversation_id: UUID, workspace: CurrentWorkspace, session: SessionDep
):
    conversation = (
        await session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.workspace_id == workspace.id
            )
        )
    ).scalar_one_or_none()
    if not conversation:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    messages = (
        (
            await session.execute(
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.created_at)
            )
        )
        .scalars()
        .all()
    )
    return [
        MessageOut(
            id=m.id,
            role=m.role,
            content=m.content,
            citations=m.citations or [],
            mode=m.mode,
            created_at=m.created_at,
        )
        for m in messages
    ]


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: UUID,
    request: Request,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: SessionDep,
):
    conversation = (
        await session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.workspace_id == workspace.id
            )
        )
    ).scalar_one_or_none()
    if not conversation:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    await session.execute(delete(Conversation).where(Conversation.id == conversation_id))
    await record_audit(
        session,
        workspace.id,
        user.id,
        "conversation.deleted",
        "conversation",
        str(conversation_id),
        {},
        client_ip(request),
    )
    await session.commit()


@router.post("/chat", response_model=ChatResponse)
async def chat(
    body: ChatRequest,
    request: Request,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: SessionDep,
    _budget: AIBudget,
):
    started = time.perf_counter()
    conversation = await _resolve_conversation(session, workspace, user, body)
    history = await rag.load_history(session, conversation.id)
    outcome = await rag.answer(
        session,
        workspace,
        user.id,
        body.question,
        conversation_id=conversation.id,
        filters=_filters(body),
        mode=body.mode,
        limit=body.limit,
        fusion=body.fusion,
        rerank=body.rerank,
        history=history,
    )
    message = Message(
        conversation_id=conversation.id,
        role="assistant",
        content=outcome.answer,
        citations=outcome.citations,
        mode=outcome.mode,
        model=None,
        latency_ms=int((time.perf_counter() - started) * 1000),
    )
    session.add(Message(conversation_id=conversation.id, role="user", content=body.question))
    session.add(message)
    conversation.updated_at = datetime.now(UTC)
    await session.flush()
    await record_audit(
        session,
        workspace.id,
        user.id,
        "chat.answered",
        "conversation",
        str(conversation.id),
        {
            "mode": outcome.mode,
            "citations": len(outcome.citations),
            "insufficient": outcome.insufficient,
            "trace_id": outcome.trace_id,
        },
        client_ip(request),
    )
    await session.commit()

    return ChatResponse(
        conversation_id=conversation.id,
        message_id=message.id,
        answer=outcome.answer,
        mode=outcome.mode,
        model=None,
        citations=_citations(outcome.citations),
        degraded_reason=outcome.note or None,
        latency_ms=message.latency_ms,
        audit=outcome.audit,
        plan=outcome.plan,
        trace_id=outcome.trace_id,
        insufficient_evidence=outcome.insufficient,
        usage=outcome.usage,
        timings=outcome.timings,
    )


@router.post("/chat/stream")
async def chat_stream(
    body: ChatRequest,
    request: Request,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: SessionDep,
    _budget: AIBudget,
):
    conversation = await _resolve_conversation(session, workspace, user, body)
    history = await rag.load_history(session, conversation.id)
    started = time.perf_counter()

    async def sse():
        final: dict | None = None
        try:
            async for event in rag.stream_answer(
                session,
                workspace,
                user.id,
                body.question,
                conversation_id=conversation.id,
                filters=_filters(body),
                mode=body.mode,
                limit=body.limit,
                fusion=body.fusion,
                rerank=body.rerank,
                history=history,
            ):
                if event["event"] == "done":
                    final = event["data"]
                    message = Message(
                        conversation_id=conversation.id,
                        role="assistant",
                        content=final["answer"],
                        citations=final["citations"],
                        mode=final["mode"],
                        latency_ms=int((time.perf_counter() - started) * 1000),
                    )
                    session.add(
                        Message(conversation_id=conversation.id, role="user", content=body.question)
                    )
                    session.add(message)
                    conversation.updated_at = datetime.now(UTC)
                    await session.flush()
                    await record_audit(
                        session,
                        workspace.id,
                        user.id,
                        "chat.answered",
                        "conversation",
                        str(conversation.id),
                        {"mode": final["mode"], "stream": True, "trace_id": final["trace_id"]},
                        client_ip(request),
                    )
                    await session.commit()
                    event["data"] = {
                        **final,
                        "conversation_id": str(conversation.id),
                        "message_id": str(message.id),
                        "latency_ms": message.latency_ms,
                    }
                yield f"event: {event['event']}\ndata: {json.dumps(event['data'], default=str)}\n\n"
        except Exception as exc:  # client still gets a structured error event
            log.exception("chat stream failed")
            await session.rollback()
            yield (
                "event: error\ndata: "
                + json.dumps({"detail": f"{type(exc).__name__}: {exc}"[:300]})
                + "\n\n"
            )

    return StreamingResponse(
        sse(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
