"""Phase 4 benchmark: graph extraction accuracy, provenance and permissions.

Creates a throwaway database, ingests a labelled corpus through the real
ingestion pipeline, and scores the resulting knowledge graph against gold
nodes, typed relationships and provenance requirements.

Usage:
    cd backend && python3 scripts/run_phase4_eval.py
"""

import argparse
import asyncio
import json
import os
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
EVALS_DIR = BACKEND_DIR / "evals"
RESULT_PATH = EVALS_DIR / "results" / "phase4_eval.json"
GOLDEN_PATH = EVALS_DIR / "graph_golden.json"
DB_NAME = os.environ.get("EVAL_DB_NAME", "cortex_graph_eval")
DATABASE_URL = os.environ.get(
    "EVAL_DATABASE_URL", f"postgresql+asyncpg://postgres:postgres@localhost:5432/{DB_NAME}"
)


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


def prf(predicted: set, gold: set) -> dict:
    if not gold:
        return {"precision": 1.0, "recall": 1.0, "f1": 1.0, "tp": 0}
    tp = len(predicted & gold)
    precision = tp / len(predicted) if predicted else 0.0
    recall = tp / len(gold)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "tp": tp,
        "predicted": len(predicted),
        "gold": len(gold),
    }


def key(name: str, kind: str | None = None) -> str:
    return f"{name.lower()}|{kind}" if kind else name.lower()


def first_token(name: str) -> str:
    return name.split()[0].strip("()").lower()


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep-db", action="store_true")
    parser.parse_args()

    recreate_database()
    migrate()

    os.environ["DATABASE_URL"] = DATABASE_URL
    from sqlalchemy import select

    from app.core.db import SessionLocal
    from app.core.security import hash_password
    from app.models import Document, EdgeEvidence, Space, User, Workspace, WorkspaceMember
    from app.services.graph import graph_overview, graph_stats
    from app.services.ingestion import ingest_upload

    golden = json.loads(GOLDEN_PATH.read_text())

    async with SessionLocal() as session:
        owner = User(
            email="graph-owner@eval.test",
            display_name="Graph Owner",
            password_hash=hash_password("evalpass123"),
        )
        member = User(
            email="graph-member@eval.test",
            display_name="Graph Member",
            password_hash=hash_password("evalpass123"),
        )
        session.add_all([owner, member])
        await session.flush()
        workspace = Workspace(name="Graph Eval", owner_id=owner.id)
        session.add(workspace)
        await session.flush()
        session.add_all(
            [
                WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role="owner"),
                WorkspaceMember(workspace_id=workspace.id, user_id=member.id, role="member"),
            ]
        )
        general = Space(workspace_id=workspace.id, name="General", slug="general")
        private = Space(
            workspace_id=workspace.id,
            name="Compensation",
            slug="compensation",
            is_private=True,
        )
        session.add_all([general, private])
        await session.flush()
        await session.commit()

        owner_id, workspace_id = owner.id, workspace.id
        general_id, private_id = general.id, private.id

    ingest_latencies: list[float] = []
    document_ids: list[str] = []
    async with SessionLocal() as session:
        for document in golden["documents"]:
            started = time.perf_counter()
            created = await ingest_upload(
                session,
                workspace_id=workspace_id,
                user_id=owner_id,
                filename=document["filename"],
                content_type="text/markdown",
                data=document["content"].encode(),
                title=document["title"],
                space_id=general_id,
            )
            ingest_latencies.append((time.perf_counter() - started) * 1000)
            document_ids.append(str(created.id))
            await session.commit()

        started = time.perf_counter()
        overview = await graph_overview(
            session, workspace_id, owner_id, limit=500, include_documents=False
        )
        overview_latency = (time.perf_counter() - started) * 1000
        latencies = [overview_latency]
        for _ in range(4):
            started = time.perf_counter()
            await graph_overview(
                session,
                workspace_id,
                owner_id,
                limit=500,
                include_documents=False,
                kinds="technology,library,research_concept",
            )
            latencies.append((time.perf_counter() - started) * 1000)
        stats = await graph_stats(session, workspace_id, owner_id)

        evidence_rows = (
            await session.execute(select(EdgeEvidence.edge_id, EdgeEvidence.quote))
        ).all()
        quotes: dict[str, list[str]] = {}
        for edge_id, quote in evidence_rows:
            quotes.setdefault(str(edge_id), []).append(quote)
        node_names = {str(node["id"]): node["name"] for node in overview["nodes"]}

        private_titles = {golden["private_document"]["title"]}
        public_docs = (
            (
                await session.execute(
                    select(Document).where(
                        Document.workspace_id == workspace_id,
                        Document.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )

        # Restricted content is indexed only after the accuracy metrics, so the
        # benchmark corpus itself stays public; then prove a member cannot see it.
        hidden = golden["private_document"]
        await ingest_upload(
            session,
            workspace_id=workspace_id,
            user_id=owner_id,
            filename=hidden["filename"],
            content_type="text/markdown",
            data=hidden["content"].encode(),
            title=hidden["title"],
            space_id=private_id,
        )
        await session.commit()
        member_overview = await graph_overview(session, workspace_id, member.id, limit=500)

    extracted_nodes = {(node["name"].lower(), node["kind"]) for node in overview["nodes"]}
    gold_nodes = {(node["name"].lower(), node["kind"]) for node in golden["nodes"]}
    node_metrics = prf(extracted_nodes, gold_nodes)
    node_metrics["unexpected"] = sorted(
        f"{name} ({kind})" for name, kind in extracted_nodes - gold_nodes
    )
    node_metrics["missing"] = sorted(
        f"{name} ({kind})" for name, kind in gold_nodes - extracted_nodes
    )

    gold_relations = {
        (relation["source"].lower(), relation["target"].lower(), relation["relation"])
        for relation in golden["relations"]
    }
    confirmed_predictions = {
        (
            node_names.get(edge["source"], "").lower(),
            node_names.get(edge["target"], "").lower(),
            edge["relation"],
        )
        for edge in overview["edges"]
        if edge["origin"] == "confirmed" and edge["relation"] != "discusses"
    }
    inferred_predictions = {
        (
            node_names.get(edge["source"], "").lower(),
            node_names.get(edge["target"], "").lower(),
            edge["relation"],
        )
        for edge in overview["edges"]
        if edge["origin"] == "inferred" and edge["relation"] != "discusses"
    }
    relation_metrics = prf(confirmed_predictions, gold_relations)
    relation_metrics["false_positives"] = sorted(confirmed_predictions - gold_relations)
    relation_metrics["false_negatives"] = sorted(gold_relations - confirmed_predictions)
    relation_metrics["inferred_edges"] = len(inferred_predictions)

    typed_edges = [edge for edge in overview["edges"] if edge["relation"] != "discusses"]
    with_evidence = sum(1 for edge in typed_edges if quotes.get(edge["id"]))
    grounded = 0
    for edge in typed_edges:
        quote_list = quotes.get(edge["id"], [])
        if not quote_list:
            continue
        source = first_token(node_names.get(edge["source"], ""))
        target = first_token(node_names.get(edge["target"], ""))
        if any(source in quote.lower() and target in quote.lower() for quote in quote_list):
            grounded += 1
    provenance = grounded / len(typed_edges) if typed_edges else 1.0
    evidence_coverage = with_evidence / len(typed_edges) if typed_edges else 1.0

    normalised = [name.lower() for name in node_names.values()]
    duplicate_rate = 1 - (len(set(normalised)) / len(normalised)) if normalised else 0.0

    member_nodes = {node["name"].lower() for node in member_overview["nodes"]}
    leaks = sorted(
        member_nodes & {hidden["title"].lower() for hidden in [golden["private_document"]]}
    )
    leaks += sorted(member_nodes & {"sec-42"})

    privacy_ok = not leaks and all(
        not any(private_title.lower() in node for node in member_nodes)
        for private_title in private_titles
    )

    embed_latency = statistics.mean(ingest_latencies) if ingest_latencies else 0.0

    result = {
        "generated_at": datetime.now(UTC).isoformat(),
        "dataset": golden["name"],
        "database": DB_NAME,
        "corpus": {
            "documents": len(public_docs),
            "nodes": len(overview["nodes"]),
            "edges": len(overview["edges"]),
            "confirmed_edges": stats["confirmed_edges"],
            "inferred_edges": stats["inferred_edges"],
        },
        "nodes": node_metrics,
        "relations": relation_metrics,
        "provenance": {
            "typed_edges": len(typed_edges),
            "edges_with_evidence": with_evidence,
            "evidence_coverage": round(evidence_coverage, 4),
            "edges_with_matching_quote": grounded,
            "coverage": round(provenance, 4),
        },
        "duplicates": {
            "nodes": len(node_names),
            "unique_names": len(set(normalised)),
            "duplicate_rate": round(duplicate_rate, 4),
        },
        "permissions": {"member_leaks": leaks, "isolated": privacy_ok},
        "performance": {
            "overview_p50_ms": round(statistics.median(latencies), 1),
            "overview_p95_ms": round(sorted(latencies)[max(0, int(len(latencies) * 0.95) - 1)], 1),
            "overview_max_ms": round(max(latencies), 1),
            "ingest_mean_ms": round(embed_latency, 1),
        },
        "failed_checks": [],
    }

    if relation_metrics["precision"] < 0.8:
        result["failed_checks"].append("confirmed relationship precision below 0.8")
    if relation_metrics["recall"] < 0.8:
        result["failed_checks"].append("confirmed relationship recall below 0.8")
    if evidence_coverage < 1.0:
        result["failed_checks"].append("some typed edges have no source evidence")
    if provenance < 0.95:
        result["failed_checks"].append("provenance quote match below 0.95")
    if not privacy_ok:
        result["failed_checks"].append(f"restricted graph nodes leaked: {leaks}")
    if duplicate_rate > 0:
        result["failed_checks"].append("duplicate nodes present")

    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(json.dumps(result, indent=2, default=str))

    print(f"Graph: {result['corpus']['nodes']} nodes, {result['corpus']['edges']} edges")
    print(
        "Nodes      "
        f"precision={node_metrics['precision']:.3f} recall={node_metrics['recall']:.3f} "
        f"f1={node_metrics['f1']:.3f}"
    )
    print(
        "Relations  "
        f"precision={relation_metrics['precision']:.3f} recall={relation_metrics['recall']:.3f} "
        f"f1={relation_metrics['f1']:.3f} "
        f"(tp={relation_metrics['tp']}/{relation_metrics['gold']}, "
        f"{relation_metrics['inferred_edges']} inferred)"
    )
    print(
        f"Provenance evidence={evidence_coverage:.3f} "
        f"quote-match={provenance:.3f} ({grounded}/{len(typed_edges)} typed edges)"
    )
    print(f"Duplicates rate={duplicate_rate:.3f}")
    print(f"Permissions isolated={privacy_ok} leaks={leaks}")
    print(
        f"Performance overview p50={result['performance']['overview_p50_ms']}ms "
        f"max={result['performance']['overview_max_ms']}ms"
    )
    if node_metrics["missing"]:
        print(f"Missing gold nodes: {node_metrics['missing']}")
    if relation_metrics["false_positives"]:
        print(f"False-positive relations: {relation_metrics['false_positives']}")
    if relation_metrics["false_negatives"]:
        print(f"Missed relations: {relation_metrics['false_negatives']}")
    print(f"Wrote {RESULT_PATH}")
    print(json.dumps(result, indent=2))
    return 0 if not result["failed_checks"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
