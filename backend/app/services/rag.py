"""End-to-end RAG: understand → retrieve → assemble → generate → validate.

The assistant refuses when the evidence gate or citation validation fails; it
never emits an uncited factual answer. Every turn is traced (plan, retrieved
chunks, prompt, answer, usage) for audit and for the evaluation harness.
"""

import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import EvalRun, Message, RagTrace, Workspace
from app.services import llm as llm_client
from app.services.chunking import approx_tokens
from app.services.citations import audit_answer, strip_invalid_markers, used_citations
from app.services.context import ContextBundle, assemble
from app.services.llm import LLMError
from app.services.model_config import LLMConfig, embedding_config, llm_config
from app.services.query import QueryPlan, build_plan, content_terms
from app.services.retrieval import RetrievalResult, SearchFilters, search

INSUFFICIENT_ANSWER = (
    "The indexed documents do not contain enough information to answer this question."
)
_PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "rag_answer_v1.md"
SYSTEM_TEMPLATE = _PROMPT_PATH.read_text(encoding="utf-8")
PROMPT_VERSION = "rag_answer_v1"


@dataclass
class Prepared:
    question: str
    plan: QueryPlan
    retrieval: RetrievalResult
    bundle: ContextBundle
    prompt: str
    messages: list[dict] = field(default_factory=list)
    llm: LLMConfig | None = None
    retrieval_ms: int = 0


async def load_history(
    session: AsyncSession, conversation_id: UUID | None, turns: int | None = None
) -> list[dict]:
    if conversation_id is None:
        return []
    settings = get_settings()
    limit = (turns or settings.rag_history_turns) * 2
    rows = (
        (
            await session.execute(
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    history = []
    for message in reversed(rows):
        if message.role not in {"user", "assistant"}:
            continue
        content = (message.content or "").strip()
        if not content:
            continue
        history.append({"role": message.role, "content": content[:1200]})
    return history


async def rewrite_followup(
    config: LLMConfig | None, question: str, history: list[dict]
) -> str | None:
    if not config or not config.enabled or not history:
        return None
    recent = "\n".join(f"{m['role']}: {m['content'][:400]}" for m in history[-4:])
    messages = [
        {
            "role": "system",
            "content": (
                "Rewrite the user's follow-up as one standalone search question. "
                "Keep the same words where possible; add only the missing subject. "
                "Output the question only, no quotes or explanation."
            ),
        },
        {"role": "user", "content": f"Conversation:\n{recent}\n\nFollow-up: {question}"},
    ]
    try:
        response = await llm_client.complete(config, messages, max_tokens=120)
        rewritten = response.content.strip().strip('"').splitlines()[0].strip()
        return rewritten[:400] or None
    except LLMError:
        return None


async def prepare(
    session: AsyncSession,
    workspace: Workspace,
    user_id: UUID,
    question: str,
    *,
    filters: SearchFilters | None = None,
    mode: str = "hybrid",
    limit: int | None = None,
    fusion: str = "rrf",
    rerank: str = "off",
    history: list[dict] | None = None,
    expand: bool = True,
) -> Prepared:
    settings = get_settings()
    started = time.perf_counter()
    history = history or []
    config = llm_config(workspace)
    plan = build_plan(question, history=history, expanded=expand)
    if plan.followup:
        rewritten = await rewrite_followup(config, question, history)
        if rewritten:
            plan.rewrite = rewritten
            plan.search_text = rewritten
    retrieval = await search(
        session,
        workspace.id,
        user_id,
        question,
        filters,
        limit,
        mode,
        plan=plan,
        fusion=fusion,
        rerank=rerank,
        llm_config=config,
        embedding=embedding_config(workspace),
    )
    bundle = await assemble(
        session,
        user_id=user_id,
        workspace_id=workspace.id,
        plan=plan,
        results=retrieval.results,
        budget_tokens=settings.rag_context_tokens,
    )
    prompt = SYSTEM_TEMPLATE.format(evidence=bundle.prompt_block() or "(no evidence)")
    messages: list[dict] = [{"role": "system", "content": prompt}]
    for turn in history[-(settings.rag_history_turns * 2) :]:
        messages.append({"role": turn["role"], "content": turn["content"]})
    messages.append({"role": "user", "content": f"Question: {question}\n\nAnswer:"})
    return Prepared(
        question=question,
        plan=plan,
        retrieval=retrieval,
        bundle=bundle,
        prompt=prompt,
        messages=messages,
        llm=config,
        retrieval_ms=int((time.perf_counter() - started) * 1000),
    )


def _extractive_answer(bundle: ContextBundle, plan: QueryPlan) -> str:
    """Deterministic cited answer from the best passage, used when the model is
    unavailable or returns no valid citation."""
    if not bundle.passages:
        return INSUFFICIENT_ANSWER
    terms = set(content_terms(plan.search_text))
    ranked = sorted(
        bundle.passages,
        key=lambda p: sum(1 for t in terms if t in p.content.lower()),
        reverse=True,
    )
    best = ranked[0]
    sentences = [s.strip() for s in best.content.replace("\n", " ").split(". ") if s.strip()]
    chosen = [s for s in sentences if any(t in s.lower() for t in terms)][:2] or sentences[:2]
    if not chosen:
        return INSUFFICIENT_ANSWER
    text = ". ".join(s.rstrip(".") for s in chosen)
    return f"{text} [{best.marker}]"


@dataclass
class AnswerOutcome:
    answer: str
    citations: list[dict]
    audit: dict
    insufficient: bool
    mode: str
    usage: dict
    timings: dict
    trace_id: str
    note: str = ""
    plan: dict = field(default_factory=dict)
    sources: list[dict] = field(default_factory=list)


async def _persist_trace(
    session: AsyncSession,
    workspace: Workspace,
    user_id: UUID,
    conversation_id: UUID | None,
    prepared: Prepared,
    *,
    answer: str,
    citations: list[dict],
    model: str,
    mode: str,
    insufficient: bool,
    usage: dict,
    generation_ms: int,
) -> str:
    trace = RagTrace(
        workspace_id=workspace.id,
        user_id=user_id,
        conversation_id=conversation_id,
        question=prepared.question,
        plan=prepared.plan.as_dict(),
        retrieved=[
            {
                "chunk_id": str(r.chunk_id),
                "document_id": str(r.document_id),
                "title": r.document_title,
                "score": round(r.score, 6),
                "vector_score": r.vector_score,
                "keyword_score": r.keyword_score,
                "location": r.location,
            }
            for r in prepared.retrieval.results
        ],
        prompt=prepared.prompt,
        answer=answer,
        citations=citations,
        model=model,
        mode=mode,
        insufficient_evidence=insufficient,
        prompt_tokens=int(usage.get("prompt_tokens", 0)),
        completion_tokens=int(usage.get("completion_tokens", 0)),
        cost_usd=float(usage.get("cost_usd", 0.0)),
        retrieval_ms=prepared.retrieval_ms,
        generation_ms=generation_ms,
    )
    session.add(trace)
    await session.flush()
    return str(trace.id)


async def answer(
    session: AsyncSession,
    workspace: Workspace,
    user_id: UUID,
    question: str,
    *,
    conversation_id: UUID | None = None,
    filters: SearchFilters | None = None,
    mode: str = "hybrid",
    limit: int | None = None,
    fusion: str = "rrf",
    rerank: str = "off",
    history: list[dict] | None = None,
) -> AnswerOutcome:
    prepared = await prepare(
        session,
        workspace,
        user_id,
        question,
        filters=filters,
        mode=mode,
        limit=limit,
        fusion=fusion,
        rerank=rerank,
        history=history,
    )
    citations = prepared.bundle.citations()
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}
    generation_ms = 0
    note = ""
    model = prepared.llm.model if prepared.llm else ""

    if not prepared.bundle.sufficient:
        result = AnswerOutcome(
            answer=INSUFFICIENT_ANSWER,
            citations=citations,
            audit={},
            insufficient=True,
            mode="insufficient",
            usage=usage,
            timings={"retrieval_ms": prepared.retrieval_ms, "generation_ms": 0},
            trace_id="",
            note=prepared.bundle.reason,
            plan=prepared.plan.as_dict(),
            sources=citations,
        )
    elif not prepared.llm:
        text = _extractive_answer(prepared.bundle, prepared.plan)
        audit = audit_answer(text, prepared.bundle.evidence_map)
        result = AnswerOutcome(
            answer=text,
            citations=citations,
            audit=audit.as_dict(),
            insufficient=False,
            mode="extractive",
            usage=usage,
            timings={"retrieval_ms": prepared.retrieval_ms, "generation_ms": 0},
            trace_id="",
            note="no language model configured; answered extractively",
            plan=prepared.plan.as_dict(),
            sources=citations,
        )
    else:
        started = time.perf_counter()
        try:
            response = await llm_client.complete(prepared.llm, prepared.messages)
            text = response.content.strip()
            usage = {
                "prompt_tokens": response.usage.prompt_tokens,
                "completion_tokens": response.usage.completion_tokens,
                "cost_usd": response.usage.cost_usd,
            }
            model = response.model
        except LLMError as exc:
            text = _extractive_answer(prepared.bundle, prepared.plan)
            note = f"generation failed ({type(exc).__name__}); extractive fallback"
        generation_ms = int((time.perf_counter() - started) * 1000)

        text, invalid = strip_invalid_markers(text, len(prepared.bundle.passages))
        audit = audit_answer(text, prepared.bundle.evidence_map)
        insufficient = INSUFFICIENT_ANSWER.lower() in text.lower()
        answer_mode = "llm"
        if not insufficient and not audit.valid_markers:
            text = _extractive_answer(prepared.bundle, prepared.plan)
            audit = audit_answer(text, prepared.bundle.evidence_map)
            answer_mode = "extractive_fallback"
            note = "model answer had no valid citation; replaced with cited extract"
        if invalid:
            note = (
                note + "; " if note else ""
            ) + f"removed {len(invalid)} invalid citation markers"
        result = AnswerOutcome(
            answer=text,
            citations=citations,
            audit=audit.as_dict(),
            insufficient=insufficient,
            mode=answer_mode,
            usage=usage,
            timings={"retrieval_ms": prepared.retrieval_ms, "generation_ms": generation_ms},
            trace_id="",
            note=note,
            plan=prepared.plan.as_dict(),
            sources=citations,
        )

    result.citations = used_citations(result.sources, result.answer)
    trace_id = await _persist_trace(
        session,
        workspace,
        user_id,
        conversation_id,
        prepared,
        answer=result.answer,
        citations=result.sources,
        model=model,
        mode=result.mode,
        insufficient=result.insufficient,
        usage=result.usage,
        generation_ms=generation_ms,
    )
    result.trace_id = trace_id
    return result


async def stream_answer(
    session: AsyncSession,
    workspace: Workspace,
    user_id: UUID,
    question: str,
    *,
    conversation_id: UUID | None = None,
    filters: SearchFilters | None = None,
    mode: str = "hybrid",
    limit: int | None = None,
    fusion: str = "rrf",
    rerank: str = "off",
    history: list[dict] | None = None,
) -> AsyncIterator[dict]:
    """Yield ``{"event": ..., "data": ...}`` dicts for SSE."""
    prepared = await prepare(
        session,
        workspace,
        user_id,
        question,
        filters=filters,
        mode=mode,
        limit=limit,
        fusion=fusion,
        rerank=rerank,
        history=history,
    )
    citations = prepared.bundle.citations()
    yield {
        "event": "plan",
        "data": {
            "plan": prepared.plan.as_dict(),
            "retrieval": {
                "mode": prepared.retrieval.mode,
                "fusion": prepared.retrieval.fusion,
                "timings": prepared.retrieval.timings,
                "candidates": prepared.retrieval.candidates,
                "coverage": prepared.bundle.coverage,
                "sufficient": prepared.bundle.sufficient,
                "reason": prepared.bundle.reason,
            },
        },
    }
    yield {"event": "sources", "data": {"sources": citations}}

    usage = {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}
    generation_ms = 0
    note = ""
    model = prepared.llm.model if prepared.llm else ""
    text = ""
    answer_mode = "llm"
    insufficient = False

    if not prepared.bundle.sufficient:
        yield {"event": "token", "data": {"text": INSUFFICIENT_ANSWER}}
        text = INSUFFICIENT_ANSWER
        insufficient = True
        answer_mode = "insufficient"
        note = prepared.bundle.reason
    elif not prepared.llm:
        text = _extractive_answer(prepared.bundle, prepared.plan)
        yield {"event": "token", "data": {"text": text}}
        answer_mode = "extractive"
        note = "no language model configured; answered extractively"
    else:
        started = time.perf_counter()
        try:
            async for event in llm_client.stream(prepared.llm, prepared.messages):
                if "delta" in event:
                    text += event["delta"]
                    yield {"event": "token", "data": {"text": event["delta"]}}
                elif "done" in event:
                    done = event["done"]
                    usage = {
                        "prompt_tokens": done.usage.prompt_tokens,
                        "completion_tokens": done.usage.completion_tokens,
                        "cost_usd": done.usage.cost_usd,
                    }
                    model = done.model or model
        except LLMError as exc:
            note = f"generation failed ({type(exc).__name__}); extractive fallback"
            answer_mode = "extractive_fallback"
            text = _extractive_answer(prepared.bundle, prepared.plan)
            yield {"event": "replace", "data": {"text": text, "reason": note}}
        generation_ms = int((time.perf_counter() - started) * 1000)
        if not usage["completion_tokens"]:
            usage["completion_tokens"] = approx_tokens(text)
            usage["prompt_tokens"] = approx_tokens(prepared.prompt)
            usage["cost_usd"] = prepared.llm.cost(
                usage["prompt_tokens"], usage["completion_tokens"]
            )

    if not usage["completion_tokens"] and text:
        usage["completion_tokens"] = approx_tokens(text)
        usage["prompt_tokens"] = usage["prompt_tokens"] or approx_tokens(prepared.prompt)
        usage["cost_usd"] = (
            prepared.llm.cost(usage["prompt_tokens"], usage["completion_tokens"])
            if prepared.llm
            else 0.0
        )

    cleaned, invalid = strip_invalid_markers(text, len(prepared.bundle.passages))
    audit = audit_answer(cleaned, prepared.bundle.evidence_map)
    if INSUFFICIENT_ANSWER.lower() in cleaned.lower():
        insufficient = True
    elif answer_mode == "llm" and not audit.valid_markers:
        fallback = _extractive_answer(prepared.bundle, prepared.plan)
        cleaned = fallback
        audit = audit_answer(cleaned, prepared.bundle.evidence_map)
        answer_mode = "extractive_fallback"
        note = (
            note + "; " if note else ""
        ) + "model answer had no valid citation; replaced with cited extract"
        yield {"event": "replace", "data": {"text": fallback, "reason": note}}
    if invalid:
        note = (note + "; " if note else "") + f"removed {len(invalid)} invalid citation markers"
    if cleaned != text and answer_mode != "extractive_fallback":
        # Out-of-range markers were stripped; let the client re-render cleanly.
        yield {
            "event": "replace",
            "data": {"text": cleaned, "reason": "invalid citation markers removed"},
        }

    trace_id = await _persist_trace(
        session,
        workspace,
        user_id,
        conversation_id,
        prepared,
        answer=cleaned,
        citations=citations,
        model=model,
        mode=answer_mode,
        insufficient=insufficient,
        usage=usage,
        generation_ms=generation_ms,
    )
    yield {
        "event": "done",
        "data": {
            "answer": cleaned,
            "citations": used_citations(citations, cleaned),
            "audit": audit.as_dict(),
            "insufficient": insufficient,
            "mode": answer_mode,
            "note": note,
            "usage": usage,
            "timings": {
                "retrieval_ms": prepared.retrieval_ms,
                "generation_ms": generation_ms,
            },
            "trace_id": trace_id,
            "plan": prepared.plan.as_dict(),
        },
    }


async def save_eval_run(
    session: AsyncSession,
    workspace_id: UUID,
    *,
    dataset: str,
    kind: str,
    config: dict,
    metrics: dict,
    results: list[dict],
) -> str:
    run = EvalRun(
        workspace_id=workspace_id,
        dataset=dataset,
        kind=kind,
        config=config,
        metrics=metrics,
        results=results,
    )
    session.add(run)
    await session.flush()
    return str(run.id)
