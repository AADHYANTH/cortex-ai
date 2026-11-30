"""Retrieval evaluation over a caller-supplied golden set.

The CLI harness (``scripts/run_phase3_eval.py``) uses the same metric functions
against the checked-in benchmark; this endpoint lets the team re-run a small
set against the live workspace after changing corpus or settings.
"""

import time
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.api.deps import CurrentUser, CurrentWorkspace, SessionDep
from app.models import EvalRun
from app.schemas import EvalRequest, EvalResponse
from app.services.evaluation import retrieval_metrics
from app.services.model_config import embedding_config, llm_config
from app.services.query import build_plan
from app.services.rag import save_eval_run
from app.services.retrieval import search

router = APIRouter(tags=["evaluations"])


@router.post("/evals/run", response_model=EvalResponse)
async def run_eval(
    body: EvalRequest, workspace: CurrentWorkspace, user: CurrentUser, session: SessionDep
):
    rows: list[dict] = []
    for question in body.questions:
        started = time.perf_counter()
        plan = build_plan(question.question)
        result = await search(
            session,
            workspace.id,
            user.id,
            question.question,
            None,
            body.k,
            body.mode,
            plan=plan,
            fusion=body.fusion,
            rerank=body.rerank,
            llm_config=llm_config(workspace),
            embedding=embedding_config(workspace),
        )
        latency_ms = int((time.perf_counter() - started) * 1000)
        titles = [r.document_title for r in result.results]
        rows.append(
            {
                "id": question.id,
                "question": question.question,
                "answerable": question.answerable,
                "retrieved_titles": titles,
                "relevant_titles": question.expected_document_titles,
                "forbidden_titles": question.forbidden_document_titles,
                "latency_ms": latency_ms,
                "top_score": round(result.results[0].score, 4) if result.results else 0.0,
            }
        )
    metrics = retrieval_metrics(rows, body.k)
    run_id = await save_eval_run(
        session,
        workspace.id,
        dataset=body.dataset,
        kind="retrieval",
        config={"mode": body.mode, "fusion": body.fusion, "rerank": body.rerank, "k": body.k},
        metrics=metrics,
        results=rows,
    )
    await session.commit()
    return EvalResponse(run_id=run_id, dataset=body.dataset, metrics=metrics, per_question=rows)


@router.get("/evals/runs")
async def list_runs(workspace: CurrentWorkspace, session: SessionDep, limit: int = 20):
    rows = (
        (
            await session.execute(
                select(EvalRun)
                .where(EvalRun.workspace_id == workspace.id)
                .order_by(EvalRun.created_at.desc())
                .limit(min(limit, 50))
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(run.id),
            "dataset": run.dataset,
            "kind": run.kind,
            "config": run.config,
            "metrics": run.metrics,
            "created_at": run.created_at,
        }
        for run in rows
    ]


@router.get("/evals/runs/{run_id}")
async def get_run(run_id: UUID, workspace: CurrentWorkspace, session: SessionDep):
    run = (
        await session.execute(
            select(EvalRun).where(EvalRun.id == run_id, EvalRun.workspace_id == workspace.id)
        )
    ).scalar_one_or_none()
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Evaluation run not found")
    return {
        "id": str(run.id),
        "dataset": run.dataset,
        "kind": run.kind,
        "config": run.config,
        "metrics": run.metrics,
        "results": run.results,
        "created_at": run.created_at,
    }
