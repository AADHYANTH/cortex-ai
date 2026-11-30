"""Phase 8 performance benchmarks against a disposable database.

Starts a real API on a spare port, ingests a synthetic corpus, then measures
ingestion, PDF extraction, embedding, keyword/vector/hybrid search, RAG,
graph queries, memory retrieval, incremental sync and concurrent requests.

    python scripts/benchmark_phase8.py
    python scripts/benchmark_phase8.py --json      # machine-readable output

The database ``cortex_bench`` is dropped and recreated; no other database is
touched.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import psycopg2

BACKEND_DIR = Path(__file__).resolve().parents[1]
BENCH_DB = "cortex_bench"
ADMIN_DSN = "postgresql://postgres:postgres@localhost:5432/postgres"
PORT = 8011
BASE_URL = f"http://127.0.0.1:{PORT}"

genres = [
    "vector retrieval",
    "knowledge graph",
    "document ingestion",
    "memory synchronisation",
    "research planning",
    "access control",
]


def corpus_document(index: int) -> tuple[str, str]:
    genre = genres[index % len(genres)]
    topic = f"{genre} note {index}"
    body = "\n\n".join(
        f"Paragraph {part} about {genre}: the system records evidence, keeps "
        f"provenance for chunk {index}-{part}, and answers with citations."
        for part in range(1, 7)
    )
    return f"{topic}.md", f"# {topic}\n\n{body}\n"


def reset_database() -> None:
    conn = psycopg2.connect(ADMIN_DSN)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {BENCH_DB} WITH (FORCE)")
        cur.execute(f"CREATE DATABASE {BENCH_DB}")
    conn.close()


def migrate(env: dict[str, str]) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=env,
        check=True,
        capture_output=True,
    )


def wait_for_http(client: httpx.Client, path: str, timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            client.get(path)
        except httpx.HTTPError:
            time.sleep(0.2)
            continue
        return
    raise RuntimeError(f"{path} did not become ready")


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    position = min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1))))
    return ordered[position]


def summary(values: list[float]) -> dict:
    return {
        "count": len(values),
        "p50_ms": round(statistics.median(values), 1),
        "p95_ms": round(percentile(values, 0.95), 1),
        "max_ms": round(max(values), 1),
    }


def upload(
    client: httpx.Client, auth: dict[str, str], name: str, data: bytes, space_id: str
) -> dict:
    response = client.post(
        "/api/v1/documents",
        headers=auth,
        files={"file": (name, data, "text/markdown")},
        params={"space_id": space_id},
    )
    response.raise_for_status()
    return response.json()


def wait_document(client: httpx.Client, auth: dict[str, str], document_id: str) -> dict:
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        body = client.get(f"/api/v1/documents/{document_id}", headers=auth).json()
        if body["status"] in {"ready", "failed"}:
            return body
        time.sleep(0.05)
    raise RuntimeError(f"document {document_id} did not finish")


def make_pdf(text: str) -> bytes:
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 96), text, fontsize=12)
    payload = doc.tobytes()
    doc.close()
    return payload


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    workdir = Path(tempfile.mkdtemp(prefix="cortex-bench-"))
    storage = workdir / "storage"
    storage.mkdir()
    env = {
        **os.environ,
        "DATABASE_URL": f"postgresql+asyncpg://postgres:postgres@localhost:5432/{BENCH_DB}",
        "STORAGE_DIR": str(storage),
        "LLM_BASE_URL": "",
        "APP_ENV": "test",
        "REQUIRE_WORKER": "false",
    }
    results: dict[str, dict] = {}
    reset_database()
    migrate(env)
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
        ],
        cwd=BACKEND_DIR,
        env=env,
        stdout=(workdir / "server.log").open("w"),
        stderr=subprocess.STDOUT,
    )
    try:
        with httpx.Client(base_url=BASE_URL, timeout=180) as client:
            wait_for_http(client, "/api/v1/healthz")
            registered = client.post(
                "/api/v1/auth/register",
                json={
                    "email": f"bench-{int(time.time())}@example.com",
                    "password": "correct-horse-9",
                    "display_name": "bench",
                },
            )
            registered.raise_for_status()
            auth = {"Authorization": f"Bearer {registered.json()['access_token']}"}
            space = client.post("/api/v1/spaces", headers=auth, json={"name": "Bench"}).json()

            timings: list[float] = []
            for index in range(24):
                name, text = corpus_document(index)
                started = time.perf_counter()
                document = upload(client, auth, name, text.encode(), space["id"])
                wait_document(client, auth, document["id"])
                timings.append((time.perf_counter() - started) * 1000)
            results["ingestion_markdown"] = {
                **summary(timings),
                "docs_per_second": round(24 / (sum(timings) / 1000), 2),
            }

            pdf_timings: list[float] = []
            for index in range(5):
                started = time.perf_counter()
                document = upload(
                    client,
                    auth,
                    f"report-{index}.pdf",
                    make_pdf(corpus_document(index)[1]),
                    space["id"],
                )
                wait_document(client, auth, document["id"])
                pdf_timings.append((time.perf_counter() - started) * 1000)
            results["ingestion_pdf"] = summary(pdf_timings)

            queries = [
                "vector retrieval evidence",
                "knowledge graph corrections",
                "document ingestion provenance",
                "memory synchronisation conflicts",
                "research planning stages",
                "access control permissions",
                "chunk citations",
                "reciprocal rank fusion",
                "pgvector cosine distance",
                "background worker recovery",
            ]
            by_mode: dict[str, list[float]] = {"keyword": [], "vector": [], "hybrid": []}
            for mode in by_mode:
                for query in queries:
                    started = time.perf_counter()
                    response = client.post(
                        "/api/v1/search",
                        headers=auth,
                        json={"query": query, "mode": mode, "limit": 8},
                    )
                    response.raise_for_status()
                    by_mode[mode].append((time.perf_counter() - started) * 1000)
            for mode, values in by_mode.items():
                results[f"search_{mode}"] = summary(values)

            rag_timings: list[float] = []
            cited = 0
            for query in queries[:8]:
                started = time.perf_counter()
                response = client.post(
                    "/api/v1/chat", headers=auth, json={"question": query, "limit": 8}
                )
                response.raise_for_status()
                rag_timings.append((time.perf_counter() - started) * 1000)
                cited += 1 if response.json().get("citations") else 0
            results["rag_answer"] = {**summary(rag_timings), "with_citations": cited}

            graph_timings: list[float] = []
            for query in queries[:8]:
                started = time.perf_counter()
                client.get("/api/v1/graph/search", headers=auth, params={"q": query.split()[0]})
                graph_timings.append((time.perf_counter() - started) * 1000)
            results["graph_search"] = summary(graph_timings)

            for index in range(20):
                client.post(
                    "/api/v1/memory",
                    headers=auth,
                    json={"content": f"Bench memory item {index} about retrieval evidence."},
                )
            memory_timings: list[float] = []
            for _ in range(10):
                started = time.perf_counter()
                client.get(
                    "/api/v1/memory/search", headers=auth, params={"q": "retrieval evidence"}
                )
                memory_timings.append((time.perf_counter() - started) * 1000)
            results["memory_search"] = summary(memory_timings)

            corpus = workdir / "corpus"
            corpus.mkdir()
            for index in range(20):
                (corpus / f"file-{index}.md").write_text(
                    corpus_document(index)[1], encoding="utf-8"
                )
            source = client.post(
                "/api/v1/sync/sources",
                headers=auth,
                json={"connector": "folder", "name": "bench", "config": {"root": str(corpus)}},
            )
            source.raise_for_status()
            job = client.post(f"/api/v1/sync/sources/{source.json()['id']}/jobs", headers=auth)
            job.raise_for_status()
            full_started = time.perf_counter()
            while client.get(f"/api/v1/sync/jobs/{job.json()['id']}", headers=auth).json()[
                "status"
            ] not in {"succeeded", "failed", "cancelled"}:
                time.sleep(0.1)
            results["sync_full"] = {
                "duration_ms": round((time.perf_counter() - full_started) * 1000, 1)
            }

            (corpus / "file-0.md").write_text("# changed\n\nnew sentence\n", encoding="utf-8")
            job = client.post(f"/api/v1/sync/sources/{source.json()['id']}/jobs", headers=auth)
            job.raise_for_status()
            incremental_started = time.perf_counter()
            while client.get(f"/api/v1/sync/jobs/{job.json()['id']}", headers=auth).json()[
                "status"
            ] not in {"succeeded", "failed", "cancelled"}:
                time.sleep(0.1)
            results["sync_incremental"] = {
                "duration_ms": round((time.perf_counter() - incremental_started) * 1000, 1)
            }

            def list_documents() -> float:
                started = time.perf_counter()
                client.get("/api/v1/documents", headers=auth)
                return (time.perf_counter() - started) * 1000

            with ThreadPoolExecutor(max_workers=10) as pool:
                concurrent = list(pool.map(lambda _: list_documents(), range(30)))
            results["concurrent_document_list"] = summary(concurrent)
    finally:
        server.terminate()
        try:
            server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            server.kill()
        shutil.rmtree(workdir, ignore_errors=True)
        reset_database()

    if args.json:
        print(json.dumps(results, indent=2))
        return 0
    print("| Area | Requests | p50 ms | p95 ms | max ms | Notes |")
    print("|---|---|---|---|---|---|")
    labels = {
        "ingestion_markdown": "Markdown ingestion",
        "ingestion_pdf": "PDF extraction",
        "search_keyword": "Keyword search",
        "search_vector": "Vector search",
        "search_hybrid": "Hybrid search",
        "rag_answer": "Grounded answer",
        "graph_search": "Graph query",
        "memory_search": "Memory retrieval",
        "sync_full": "Full sync",
        "sync_incremental": "Incremental sync",
        "concurrent_document_list": "Concurrent list (30)",
    }
    for key, stats in results.items():
        notes = ""
        if "docs_per_second" in stats:
            notes = f"{stats['docs_per_second']} docs/s"
        if "with_citations" in stats:
            notes = f"{stats['with_citations']} answers with citations"
        if "duration_ms" in stats:
            print(f"| {labels[key]} | 1 job | {stats['duration_ms']} | – | – | |")
            continue
        print(
            f"| {labels[key]} | {stats['count']} | {stats['p50_ms']} | "
            f"{stats['p95_ms']} | {stats['max_ms']} | {notes} |"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
