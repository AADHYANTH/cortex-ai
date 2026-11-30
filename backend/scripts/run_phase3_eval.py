"""Phase 3 benchmark: retrieval quality, RAG quality and permission isolation.

Creates a throwaway database, ingests the fixture corpus through the real
ingestion pipeline, then runs the golden questions in several retrieval modes
and through the full RAG path with the configured model.

Usage:
    cd backend && python3 scripts/run_phase3_eval.py [--judge] [--no-rag]
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
EVALS_DIR = BACKEND_DIR / "evals"
RESULT_PATH = EVALS_DIR / "results" / "phase3_eval.json"
DB_NAME = os.environ.get("EVAL_DB_NAME", "cortex_eval")
DATABASE_URL = os.environ.get(
    "EVAL_DATABASE_URL", f"postgresql+asyncpg://postgres:postgres@localhost:5432/{DB_NAME}"
)

CONTENT_TYPES = {
    ".md": "text/markdown",
    ".py": "text/x-python",
    ".csv": "text/csv",
    ".json": "application/json",
    ".html": "text/html",
    ".txt": "text/plain",
}


def recreate_database() -> None:
    import psycopg2
    from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT

    conn = psycopg2.connect(
        dbname="postgres",
        user=os.environ.get("PGUSER", "postgres"),
        password=os.environ.get("PGPASSWORD", "postgres"),
        host="localhost",
    )
    conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    with conn.cursor() as cur:
        cur.execute(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)')
        cur.execute(f'CREATE DATABASE "{DB_NAME}"')
    conn.close()


def migrate() -> None:
    env = {**os.environ, "DATABASE_URL": DATABASE_URL}
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=env,
        check=True,
        capture_output=True,
    )


def normalize(text: str) -> str:
    return (text or "").lower().replace(",", "").replace("$", "").replace("percent", "%")


def terms_present(text: str, terms: list[str]) -> int:
    haystack = normalize(text)
    return sum(1 for term in terms if normalize(term) in haystack)


async def seed_corpus(session):
    from app.core.security import hash_password
    from app.models import Source, Space, User, Workspace, WorkspaceMember
    from app.services.ingestion import ingest_upload

    golden = json.loads((EVALS_DIR / "golden.json").read_text())
    owner = User(
        email="owner@eval.test",
        display_name="Eval Owner",
        password_hash=hash_password("evalpass123"),
    )
    member = User(
        email="member@eval.test",
        display_name="Eval Member",
        password_hash=hash_password("evalpass123"),
    )
    session.add_all([owner, member])
    await session.flush()
    workspace = Workspace(
        name="Cortex Eval",
        owner_id=owner.id,
        settings={"models": {"llm": {"max_tokens": 700}}},
    )
    session.add(workspace)
    await session.flush()
    session.add_all(
        [
            WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role="owner"),
            WorkspaceMember(workspace_id=workspace.id, user_id=member.id, role="member"),
        ]
    )
    general = Space(workspace_id=workspace.id, name="General", slug="general")
    compensation = Space(
        workspace_id=workspace.id,
        name="Compensation",
        slug="compensation",
        description="Restricted people-ops material",
        is_private=True,
    )
    session.add_all([general, compensation])
    await session.flush()
    sources = {
        "engineering-handbook": Source(
            workspace_id=workspace.id, kind="folder", name="engineering-handbook"
        ),
        "people-ops": Source(workspace_id=workspace.id, kind="folder", name="people-ops"),
        "incident-registry": Source(
            workspace_id=workspace.id,
            kind="folder",
            name="incident-registry",
            access_scope="restricted",
        ),
    }
    session.add_all(sources.values())
    await session.flush()
    spaces = {"general": general, "compensation": compensation}

    ingested = []
    for doc in golden["documents"]:
        path = EVALS_DIR / "corpus" / doc["path"]
        data = path.read_bytes()
        document = await ingest_upload(
            session,
            workspace.id,
            owner.id,
            path.name,
            CONTENT_TYPES.get(path.suffix, "application/octet-stream"),
            data,
            title=doc["title"],
            source_id=sources[doc["source"]].id,
            space_id=spaces[doc["space"]].id,
        )
        await session.commit()
        ingested.append(
            {
                "title": doc["title"],
                "status": document.status,
                "chunks": (document.metadata_ or {}).get("chunk_count", 0),
                "space": doc["space"],
                "source": doc["source"],
            }
        )
    return golden, owner, member, workspace, ingested


async def run_retrieval_config(session, workspace, user, questions, k, **kwargs):
    from app.services.query import build_plan
    from app.services.retrieval import search

    rows = []
    for question in questions:
        started = time.perf_counter()
        plan = build_plan(question["question"])
        result = await search(
            session,
            workspace.id,
            user.id,
            question["question"],
            None,
            k,
            kwargs.get("mode", "hybrid"),
            plan=plan,
            fusion=kwargs.get("fusion", "rrf"),
            rerank=kwargs.get("rerank", "off"),
        )
        latency_ms = int((time.perf_counter() - started) * 1000)
        titles = [r.document_title for r in result.results]
        rows.append(
            {
                "id": question["id"],
                "question": question["question"],
                "answerable": question.get("answerable", True),
                "retrieved_titles": titles,
                "relevant_titles": question.get("expected_documents", []),
                "forbidden_titles": question.get("forbidden_documents", []),
                "latency_ms": latency_ms,
                "top_score": round(result.results[0].score, 4) if result.results else 0.0,
                "expansions": result.plan.expansions,
            }
        )
    return rows


async def judge_answer(config, question, answer, evidence):
    from app.services.llm import LLMError, complete, parse_json_object

    if config is None or not config.enabled:
        return None
    messages = [
        {
            "role": "system",
            "content": (
                "You are a strict grader. Decide whether every factual claim in the "
                "answer is supported by the evidence. Return JSON only: "
                '{"supported": true|false, "unsupported_claims": ["..."]}'
            ),
        },
        {
            "role": "user",
            "content": f"Question: {question}\n\nEvidence:\n{evidence[:6000]}\n\nAnswer:\n{answer}",
        },
    ]
    try:
        response = await complete(config, messages, json_mode=True, max_tokens=200)
        data = parse_json_object(response.content)
        return {
            "supported": bool(data.get("supported")),
            "unsupported_claims": data.get("unsupported_claims") or [],
        }
    except LLMError as exc:
        return {"supported": None, "error": type(exc).__name__}


async def run_rag(session, workspace, user, questions, *, judge: bool):
    from sqlalchemy import select

    from app.models import Chunk
    from app.services import rag
    from app.services.model_config import llm_config

    config = llm_config(workspace)
    rows = []
    for question in questions:
        started = time.perf_counter()
        answer = await rag.answer(
            session, workspace, user.id, question["question"], rerank="lexical", limit=8
        )
        await session.commit()
        latency_ms = int((time.perf_counter() - started) * 1000)
        chunk_ids = [c["chunk_id"] for c in answer.citations]
        contents = {}
        if chunk_ids:
            for chunk in (
                await session.execute(select(Chunk).where(Chunk.id.in_(chunk_ids)))
            ).scalars():
                contents[str(chunk.id)] = chunk.content

        expected_docs = set(question.get("expected_documents", []))
        expected_terms = question.get("expected_terms", [])
        correct = 0
        for citation in answer.citations:
            if citation["document_title"] not in expected_docs:
                continue
            if expected_terms and not any(
                normalize(term) in normalize(contents.get(citation["chunk_id"], ""))
                for term in expected_terms
            ):
                continue
            correct += 1
        citations_total = len(answer.citations)
        cited_docs = {c["document_title"] for c in answer.citations}
        leak = bool(cited_docs & set(question.get("forbidden_documents", [])))

        if question.get("answerable", True):
            term_hit = terms_present(answer.answer, expected_terms) if expected_terms else None
            term_match = None if term_hit is None else term_hit == len(expected_terms)
            refusal_ok = not answer.insufficient
        else:
            term_match = None
            refusal_ok = answer.insufficient

        judged = None
        if judge and answer.citations and not answer.insufficient:
            judged = await judge_answer(
                config,
                question["question"],
                answer.answer,
                "\n\n".join(contents.values()),
            )

        rows.append(
            {
                "id": question["id"],
                "question": question["question"],
                "answer": answer.answer,
                "mode": answer.mode,
                "insufficient": answer.insufficient,
                "note": answer.note,
                "citations": answer.citations,
                "citations_total": citations_total,
                "citations_correct": correct,
                "term_match": term_match,
                "refusal_ok": refusal_ok,
                "permission_leak": leak,
                "unsupported_rate": answer.audit.get("unsupported_rate", 0.0)
                if answer.audit
                else 0.0,
                "audit": answer.audit,
                "latency_ms": latency_ms,
                "usage": answer.usage,
                "judge": judged,
                "trace_id": answer.trace_id,
            }
        )
    return rows, config


def summarize_rag(rows, config) -> dict:
    from app.services.evaluation import mean, percentile

    unanswerable = [r for r in rows if r["id"] in {"q21", "q22", "q23", "q24"}]
    answerable = [r for r in rows if r not in unanswerable]
    citations_total = sum(r["citations_total"] for r in rows)
    citations_correct = sum(r["citations_correct"] for r in rows)
    judged = [
        r["judge"] for r in rows if r.get("judge") and r["judge"].get("supported") is not None
    ]
    usage = {
        "prompt_tokens": sum(r["usage"].get("prompt_tokens", 0) for r in rows),
        "completion_tokens": sum(r["usage"].get("completion_tokens", 0) for r in rows),
        "cost_usd": round(sum(r["usage"].get("cost_usd", 0.0) for r in rows), 6),
    }
    return {
        "model": config.model if config else "",
        "answers": len(rows),
        "answer_term_match_rate": round(
            mean(
                [1.0 if r["term_match"] else 0.0 for r in answerable if r["term_match"] is not None]
            ),
            4,
        ),
        "answerable_refusal_rate": round(
            mean([1.0 if r["insufficient"] else 0.0 for r in answerable]), 4
        ),
        "citation_precision": round(citations_correct / citations_total, 4)
        if citations_total
        else 0.0,
        "citations_total": citations_total,
        "answers_with_citations": sum(1 for r in rows if r["citations_total"]),
        "unsupported_claim_rate": round(mean([r["unsupported_rate"] for r in rows]), 4),
        "unanswerable_count": len(unanswerable),
        "unanswerable_refusal_accuracy": round(
            mean([1.0 if r["insufficient"] else 0.0 for r in unanswerable]), 4
        ),
        "permission_leaks": sum(1 for r in rows if r["permission_leak"]),
        "latency_p50_ms": round(percentile([r["latency_ms"] for r in rows], 50), 1),
        "latency_p95_ms": round(percentile([r["latency_ms"] for r in rows], 95), 1),
        "judged_answers": len(judged),
        "judge_support_rate": round(mean([1.0 if j["supported"] else 0.0 for j in judged]), 4)
        if judged
        else None,
        "usage": usage,
        "modes": {
            mode: sum(1 for r in rows if r["mode"] == mode) for mode in {r["mode"] for r in rows}
        },
    }


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--judge", action="store_true", help="run the LLM support judge")
    parser.add_argument("--no-rag", action="store_true", help="skip generation")
    args = parser.parse_args()

    os.environ["DATABASE_URL"] = DATABASE_URL
    print(f"Recreating database {DB_NAME} …")
    recreate_database()
    print("Running migrations …")
    migrate()

    from app.core.db import SessionLocal
    from app.services.embeddings import embedding_config
    from app.services.evaluation import retrieval_metrics
    from app.services.permissions import ensure_default_space
    from app.services.rag import save_eval_run

    async with SessionLocal() as session:
        golden, owner, member, workspace, ingested = await seed_corpus(session)
        await ensure_default_space(session, workspace.id)
        await session.commit()
        print("Corpus:")
        for doc in ingested:
            print(f"  {doc['status']:8} {doc['chunks']:3} chunks  {doc['title']}")

        questions = golden["questions"]
        public = [q for q in questions if not q.get("restricted")]
        restricted = [q for q in questions if q.get("restricted")]

        configs = {
            "keyword": {"mode": "keyword"},
            "vector": {"mode": "vector"},
            "hybrid_rrf": {"mode": "hybrid", "fusion": "rrf"},
            "hybrid_weighted": {"mode": "hybrid", "fusion": "weighted"},
            "hybrid_rerank": {"mode": "hybrid", "fusion": "rrf", "rerank": "lexical"},
        }
        retrieval: dict = {}
        for name, settings in configs.items():
            rows = await run_retrieval_config(session, workspace, owner, public, 10, **settings)
            metrics = retrieval_metrics(rows, 10)
            retrieval[name] = {"config": settings, "metrics": metrics, "per_question": rows}
            await save_eval_run(
                session,
                workspace.id,
                dataset=golden["name"],
                kind="retrieval",
                config=settings,
                metrics=metrics,
                results=rows,
            )
            await session.commit()
            print(
                f"  {name:18} recall@10={metrics['recall@10']:.3f} "
                f"mrr={metrics['mrr']:.3f} ndcg={metrics['ndcg@10']:.3f} "
                f"p95={metrics['latency_p95_ms']}ms"
            )

        member_questions = public + restricted
        member_rows = await run_retrieval_config(
            session, workspace, member, member_questions, 20, mode="hybrid"
        )
        member_metrics = retrieval_metrics(member_rows, 20)
        leaks = [
            row["id"]
            for row in member_rows
            if set(row["retrieved_titles"]) & set(row["forbidden_titles"])
        ]
        print(f"  member isolation  leaks={len(leaks)}  {leaks}")

        rag_rows: list = []
        rag_metrics: dict = {}
        member_rag_rows: list = []
        if not args.no_rag:
            rag_rows, llm = await run_rag(session, workspace, owner, public, judge=args.judge)
            rag_metrics = summarize_rag(rag_rows, llm)
            await save_eval_run(
                session,
                workspace.id,
                dataset=golden["name"],
                kind="rag",
                config={"model": rag_metrics["model"], "rerank": "lexical", "k": 8},
                metrics=rag_metrics,
                results=rag_rows,
            )
            await session.commit()
            print(
                f"  rag  term_match={rag_metrics['answer_term_match_rate']:.3f} "
                f"citation_precision={rag_metrics['citation_precision']:.3f} "
                f"unsupported={rag_metrics['unsupported_claim_rate']:.3f} "
                f"refusal={rag_metrics['unanswerable_refusal_accuracy']:.3f}"
            )
            member_rag_rows, _ = await run_rag(session, workspace, member, restricted, judge=False)
            member_leaks = [r["id"] for r in member_rag_rows if r["permission_leak"]]
            print(f"  member restricted rag leaks={member_leaks}")

        result = {
            "generated_at": datetime.now(UTC).isoformat(),
            "dataset": golden["name"],
            "database": DB_NAME,
            "embedding": embedding_config(workspace).id,
            "corpus": ingested,
            "retrieval": {
                name: {"config": value["config"], "metrics": value["metrics"]}
                for name, value in retrieval.items()
            },
            "permissions": {
                "member_metrics": member_metrics,
                "leaks": leaks,
                "restricted_rag_leaks": [r["id"] for r in member_rag_rows if r["permission_leak"]],
                "member_answers": [
                    {
                        "id": r["id"],
                        "question": r["question"],
                        "answer": r["answer"],
                        "insufficient": r["insufficient"],
                        "citations": [c["document_title"] for c in r["citations"]],
                    }
                    for r in member_rag_rows
                ],
            },
            "rag": rag_metrics,
            "rag_questions": rag_rows
            if args.no_rag
            else [{k: v for k, v in row.items() if k != "audit"} for row in rag_rows],
            "failed_checks": [],
        }
        if leaks:
            result["failed_checks"].append(f"retrieval leaks: {leaks}")
        if member_rag_rows and any(r["permission_leak"] for r in member_rag_rows):
            result["failed_checks"].append("restricted RAG cited forbidden document")
        if rag_metrics and rag_metrics["unsupported_claim_rate"] > 0.5:
            result["failed_checks"].append("unsupported claim rate above 50%")

        RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
        RESULT_PATH.write_text(json.dumps(result, indent=2, default=str))
        print(f"\nWrote {RESULT_PATH}")
        print(json.dumps({name: v["metrics"] for name, v in retrieval.items()}, indent=2))
        if rag_metrics:
            print(json.dumps(rag_metrics, indent=2))
        return 0 if not result["failed_checks"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
