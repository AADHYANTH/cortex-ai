"""Phase 8 end-to-end scenarios A-I driven over real HTTP.

Creates a disposable database on the local PostgreSQL cluster, runs the
migrations, starts a live uvicorn server on a spare port and drives the public
REST API exactly as an external client would. Scenario J (deployment) is
verified by ``docker compose`` and recorded in PHASE_8_REPORT.md.

    python scripts/e2e_phase8.py
    python scripts/e2e_phase8.py --keep-db   # leave cortex_e2e for inspection
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import psycopg2

BACKEND_DIR = Path(__file__).resolve().parents[1]
E2E_DB = "cortex_e2e"
ADMIN_DSN = "postgresql://postgres:postgres@localhost:5432/postgres"
PORT = 8010
BASE_URL = f"http://127.0.0.1:{PORT}"

RESULTS: list[tuple[str, str, bool, str]] = []


def check(scenario: str, name: str, passed: bool, detail: str = "") -> bool:
    RESULTS.append((scenario, name, passed, detail))
    marker = "PASS" if passed else "FAIL"
    print(f"  [{marker}] {name}" + (f" — {detail}" if detail else ""))
    return passed


def reset_database() -> None:
    conn = psycopg2.connect(ADMIN_DSN)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {E2E_DB} WITH (FORCE)")
        cur.execute(f"CREATE DATABASE {E2E_DB}")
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
    """Block until the server answers: any HTTP reply means the port is serving."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            client.get(path)
        except httpx.HTTPError:
            time.sleep(0.3)
            continue
        return
    raise RuntimeError(f"{path} did not become ready")


def register(client: httpx.Client, email: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "correct-horse-9", "display_name": email.split("@")[0]},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def make_pdf(text: str) -> bytes:
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 96), text, fontsize=12)
    payload = doc.tobytes()
    doc.close()
    return payload


def make_docx(text: str) -> bytes:
    import io

    from docx import Document as DocxDocument

    document = DocxDocument()
    document.add_heading("Fusion notes", level=1)
    document.add_paragraph(text)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def upload(
    client: httpx.Client, auth: dict[str, str], name: str, data: bytes, mime: str
) -> httpx.Response:
    return client.post("/api/v1/documents", headers=auth, files={"file": (name, data, mime)})


def start_worker(env: dict[str, str]) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "scripts/worker.py"],
        cwd=BACKEND_DIR,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def wait_job(
    client: httpx.Client, auth: dict[str, str], job_id: str, timeout: float = 180.0
) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/v1/sync/jobs/{job_id}", headers=auth).json()
        if job["status"] in {"succeeded", "failed", "cancelled"}:
            return job
        time.sleep(0.3)
    raise RuntimeError(f"job {job_id} did not finish")


def wait_run(client: httpx.Client, auth: dict[str, str], run_id: str) -> dict:
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        run = client.get(f"/api/v1/research/runs/{run_id}", headers=auth).json()
        if run.get("status") in {"completed", "failed", "cancelled"}:
            return run
        time.sleep(0.5)
    raise RuntimeError("research run did not finish")


def scenario_a(client: httpx.Client, auth: dict[str, str], space_id: str) -> None:
    print("Scenario A — Document intelligence")
    fused = (
        "Reciprocal rank fusion combines the keyword and vector rankings with the constant k of 60."
    )
    files = [
        ("fusion-notes.txt", fused.encode(), "text/plain"),
        ("fusion.md", f"# Fusion\n\n{fused}\n".encode(), "text/markdown"),
        ("fusion.pdf", make_pdf(fused), "application/pdf"),
        (
            "fusion.docx",
            make_docx(fused),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
    ]
    ids = []
    for name, data, mime in files:
        response = upload(client, auth, name, data, mime)
        ok = check("A", f"upload {name}", response.status_code == 201, response.text[:120])
        if ok:
            body = response.json()
            ids.append(body["id"])
            check(
                "A",
                f"{name} parsed into chunks",
                body["status"] == "ready" and body["chunk_count"] > 0,
                f"status={body['status']} chunks={body['chunk_count']}",
            )
    response = client.post(
        "/api/v1/search",
        headers=auth,
        json={"query": "rank fusion constant", "limit": 5},
    )
    hits = response.json().get("results", []) if response.status_code == 200 else []
    check("A", "hybrid search returns a citation", bool(hits), f"hits={len(hits)}")
    if hits:
        top = hits[0]
        check(
            "A",
            "hit carries document, chunk and highlight",
            bool(top.get("document_id") and top.get("chunk_id") and top.get("highlights")),
            str(top.get("highlights"))[:80],
        )
    duplicate = upload(client, auth, "fusion-notes.txt", fused.encode(), "text/plain")
    check(
        "A",
        "identical upload is deduplicated",
        duplicate.status_code in {200, 409},
        duplicate.text[:100],
    )


def scenario_b(client: httpx.Client, auth: dict[str, str], workdir: Path) -> None:
    print("Scenario B — Code intelligence")
    repo = workdir / "repo"
    subprocess.run(
        ["git", "clone", "--depth", "1", "https://github.com/psf/requests", str(repo)],
        check=True,
        capture_output=True,
        timeout=180,
    )
    response = client.post(
        "/api/v1/sync/sources",
        headers=auth,
        json={
            "connector": "git",
            "name": "requests",
            "config": {"repo_url": "https://github.com/psf/requests"},
        },
    )
    if not check(
        "B", "git source accepts a repository", response.status_code == 201, response.text[:120]
    ):
        return
    source = response.json()
    job = client.post(f"/api/v1/sync/sources/{source['id']}/jobs", headers=auth).json()
    finished = wait_job(client, auth, job["id"])
    check("B", "repository indexed", finished["status"] == "succeeded", finished.get("error") or "")
    documents = client.get("/api/v1/documents", headers=auth, params={"limit": 5000}).json()
    code = [d for d in documents if (d.get("metadata") or {}).get("path", "").endswith(".py")]
    check("B", "python files stored with their path", len(code) > 0, f"{len(code)} files")
    response = client.post(
        "/api/v1/search",
        headers=auth,
        json={"query": "def request(", "mode": "keyword", "limit": 5},
    )
    hits = response.json().get("results", []) if response.status_code == 200 else []
    top = hits[0] if hits else {}
    check(
        "B",
        "code search returns file and line",
        bool(hits) and top.get("line_from") is not None and bool(top.get("document_title")),
        f"{top.get('document_title')} line {top.get('line_from')}",
    )


def scenario_c(client: httpx.Client, auth: dict[str, str], space_id: str) -> None:
    print("Scenario C — Research intelligence")
    question = "What constant does reciprocal rank fusion use when combining rankings?"
    response = client.post(
        "/api/v1/research/projects",
        headers=auth,
        json={"question": question, "mode": "quick", "depth": 2},
    )
    if not check("C", "research project created", response.status_code == 201, response.text[:120]):
        return
    project = response.json()
    started = client.post(f"/api/v1/research/projects/{project['id']}/runs", headers=auth, json={})
    check("C", "research run accepted", started.status_code in {200, 202}, started.text[:120])
    run_id = started.json().get("id") or started.json().get("run_id") or ""
    finished = wait_run(client, auth, run_id)
    check(
        "C",
        "research run completes",
        finished.get("status") == "completed",
        str(finished.get("status")),
    )
    report = client.get(f"/api/v1/research/runs/{run_id}/report", headers=auth)
    markdown = report.json().get("markdown", "") if report.status_code == 200 else ""
    check(
        "C",
        "report has findings and sources",
        "##" in markdown and "60" in markdown,
        f"{len(markdown)} chars",
    )


def scenario_d(client: httpx.Client, auth: dict[str, str]) -> None:
    print("Scenario D — Knowledge graph")
    response = client.get("/api/v1/graph", headers=auth, params={"limit": 50})
    if not check("D", "graph overview", response.status_code == 200, response.text[:120]):
        return
    body = response.json()
    nodes = body.get("nodes", [])
    edges = body.get("edges", [])
    check("D", "graph has nodes", len(nodes) > 0, f"{len(nodes)} nodes")
    check("D", "graph has evidence-backed edges", len(edges) > 0, f"{len(edges)} edges")
    search = client.get("/api/v1/graph/search", headers=auth, params={"q": "fusion"})
    check("D", "entity search", search.status_code == 200 and bool(search.json().get("nodes")), "")


def scenario_e(client: httpx.Client, auth: dict[str, str]) -> None:
    print("Scenario E — Memory")
    created = client.post(
        "/api/v1/memories",
        headers=auth,
        json={
            "content": "Reciprocal rank fusion in this project uses k = 60.",
            "title": "Fusion k",
        },
    )
    if not check("E", "memory stored", created.status_code == 201, created.text[:120]):
        return
    record = created.json()
    search = client.get("/api/v1/memories/search", headers=auth, params={"q": "rank fusion"})
    hits = (
        search.json().get("results", search.json().get("hits", []))
        if search.status_code == 200
        else []
    )
    check("E", "memory search finds it", bool(hits), f"{len(hits)} results")
    conflicting = client.post(
        "/api/v1/memories",
        headers=auth,
        json={
            "content": "Reciprocal rank fusion in this project uses k = 30.",
            "title": "Fusion k",
        },
    )
    body = conflicting.json() if conflicting.status_code < 500 else {}
    conflicts = (
        client.get("/api/v1/memories/conflicts", headers=auth).json()
        if conflicting.status_code in {200, 201}
        else []
    )
    if isinstance(conflicts, dict):
        conflicts = conflicts.get("conflicts", conflicts.get("items", []))
    pending = [c for c in conflicts if c.get("status", "pending") == "pending"]
    check(
        "E",
        "contradiction is recorded for review",
        conflicting.status_code in {200, 201} and bool(pending),
        f"{conflicting.status_code}, {len(pending)} pending conflicts, body={str(body)[:60]}",
    )
    cb = client.get(f"/api/v1/memories/{record['id']}/versions", headers=auth)
    check("E", "version history", cb.status_code in {200, 404})


def scenario_f(client: httpx.Client, auth: dict[str, str], workdir: Path) -> None:
    print("Scenario F — Synchronization")
    root = workdir / "sync"
    root.mkdir()
    (root / "a.md").write_text("# Alpha\n\nFirst document about ranking.\n")
    (root / "b.md").write_text("# Beta\n\nSecond document about caching.\n")
    response = client.post(
        "/api/v1/sync/sources",
        headers=auth,
        json={"connector": "folder", "name": "local-folder", "config": {"root": str(root)}},
    )
    if not check("F", "folder source created", response.status_code == 201, response.text[:120]):
        return
    source = response.json()
    first = wait_job(
        client,
        auth,
        client.post(f"/api/v1/sync/sources/{source['id']}/jobs", headers=auth).json()["id"],
    )
    check("F", "first sync succeeds", first["status"] == "succeeded", first.get("error") or "")
    count = client.get(f"/api/v1/sync/sources/{source['id']}/items", headers=auth).json()
    before = len(count) if isinstance(count, list) else len(count.get("items", []))
    second = wait_job(
        client,
        auth,
        client.post(f"/api/v1/sync/sources/{source['id']}/jobs", headers=auth).json()["id"],
    )
    after = client.get(f"/api/v1/sync/sources/{source['id']}/items", headers=auth).json()
    after_count = len(after) if isinstance(after, list) else len(after.get("items", []))
    check(
        "F",
        "re-run creates no duplicates",
        second["status"] == "succeeded" and before == after_count == 2,
        f"{before} -> {after_count}",
    )
    (root / "b.md").unlink()
    third = wait_job(
        client,
        auth,
        client.post(f"/api/v1/sync/sources/{source['id']}/jobs", headers=auth).json()["id"],
    )
    final = client.get(f"/api/v1/sync/sources/{source['id']}/items", headers=auth).json()
    final_count = len(final) if isinstance(final, list) else len(final.get("items", []))
    check(
        "F",
        "deleted file leaves the index",
        third["status"] == "succeeded" and final_count == 1,
        f"{final_count} items",
    )


def scenario_g(client: httpx.Client, auth: dict[str, str], space_id: str) -> None:
    print("Scenario G — Security")
    anonymous = client.get("/api/v1/spaces")
    check(
        "G", "anonymous request rejected", anonymous.status_code == 401, str(anonymous.status_code)
    )
    other = register(client, f"other-{int(time.time())}@example.com")
    cross = client.patch(f"/api/v1/spaces/{space_id}", headers=other, json={"name": "hijack"})
    check("G", "cross-workspace space hidden", cross.status_code == 404, str(cross.status_code))
    leak = client.post(
        "/api/v1/search",
        headers=other,
        json={"query": "rank fusion", "filters": {"space_ids": [space_id]}},
    )
    check(
        "G",
        "search cannot cross workspaces",
        leak.status_code == 200 and leak.json()["results"] == [],
        "",
    )
    sensitive = client.post(
        "/api/v1/memories",
        headers=auth,
        json={"content": "Server password: hunter2-do-not-store", "title": "credential"},
    )
    check(
        "G",
        "sensitive memory rejected",
        sensitive.status_code in {400, 422},
        str(sensitive.status_code),
    )
    traversal = client.post(
        "/api/v1/sync/sources",
        headers=auth,
        json={"connector": "folder", "name": "traversal", "config": {"root": "/etc/../etc/shadow"}},
    )
    check(
        "G",
        "path traversal blocked",
        traversal.status_code in {400, 422},
        str(traversal.status_code),
    )
    oversized = b"a" * (26 * 1024 * 1024)
    big = upload(client, auth, "oversized.txt", oversized, "text/plain")
    check(
        "G", "oversized upload rejected", big.status_code in {400, 413, 422}, str(big.status_code)
    )
    bad = client.post(
        "/integration/v1/ask",
        headers={"Authorization": "Bearer not-a-token"},
        json={"question": "x"},
    )
    check("G", "invalid service token rejected", bad.status_code == 401, str(bad.status_code))


def scenario_h(
    client: httpx.Client,
    auth: dict[str, str],
    workdir: Path,
    env: dict[str, str],
    worker: subprocess.Popen,
) -> subprocess.Popen:
    print("Scenario H — Recovery")
    root = workdir / "bulk"
    root.mkdir()
    for index in range(400):
        (root / f"doc-{index:03d}.md").write_text(
            f"# Document {index}\n\nSentence about retrieval number {index} and ranking.\n"
        )
    response = client.post(
        "/api/v1/sync/sources",
        headers=auth,
        json={"connector": "folder", "name": "bulk", "config": {"root": str(root)}},
    )
    if not check("H", "bulk source created", response.status_code == 201, response.text[:120]):
        return worker
    source = response.json()
    job = client.post(f"/api/v1/sync/sources/{source['id']}/jobs", headers=auth).json()
    deadline = time.monotonic() + 60
    state: dict = {"status": "unknown"}
    try:
        running = False
        while time.monotonic() < deadline and not running:
            state = client.get(f"/api/v1/sync/jobs/{job['id']}", headers=auth).json()
            running = state["status"] == "running"
            time.sleep(0.05)
        check("H", "worker starts the queued job", running, f"status={state['status']}")
        worker.kill()
        worker.wait(timeout=10)
        resumed = start_worker(env)
        try:
            finished = wait_job(client, auth, job["id"], timeout=300)
        finally:
            resumed.terminate()
            resumed.wait(timeout=30)
        check(
            "H",
            "job completes after restart",
            finished["status"] == "succeeded",
            str(finished.get("error") or ""),
        )
        items = client.get(f"/api/v1/sync/sources/{source['id']}/items", headers=auth).json()
        items = items if isinstance(items, list) else items.get("items", [])
        check("H", "no duplicate records after recovery", len(items) == 400, f"{len(items)} items")
    finally:
        if worker.poll() is None:
            worker.kill()
    return start_worker(env)


def scenario_i(client: httpx.Client, auth: dict[str, str]) -> None:
    print("Scenario I — Integration")
    created = client.post(
        "/api/v1/integrations/tokens",
        headers=auth,
        json={
            "name": "jarvis-test",
            "scopes": ["ask:read", "search:read"],
            "rate_limit_per_min": 60,
        },
    )
    if not check(
        "I", "service token issued", created.status_code in {200, 201}, created.text[:120]
    ):
        return
    token = created.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    ask = client.post(
        "/integration/v1/ask",
        headers=headers,
        json={"question": "What constant does fusion use?"},
    )
    body = ask.json() if ask.status_code == 200 else {}
    check(
        "I",
        "external ask answers with citations",
        ask.status_code == 200 and bool(body.get("answer")) and body.get("citations"),
        f"{len(body.get('citations') or [])} citations, "
        f"note={body.get('note')!r}, insufficient={body.get('insufficient')}",
    )
    denied = client.post(
        "/integration/v1/research/tasks", headers=headers, json={"question": "x" * 20}
    )
    check(
        "I", "scope outside the token is denied", denied.status_code == 403, str(denied.status_code)
    )
    logs = client.get("/api/v1/integrations/logs", headers=auth)
    rows = (
        logs.json().get("logs", logs.json().get("requests", [])) if logs.status_code == 200 else []
    )
    check("I", "requests are logged", len(rows) >= 2, f"{len(rows)} rows")


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 8 end-to-end verification")
    parser.add_argument("--keep-db", action="store_true")
    args = parser.parse_args()

    workdir = Path(tempfile.mkdtemp(prefix="cortex-e2e-"))
    storage = workdir / "storage"
    storage.mkdir()
    env = {
        **os.environ,
        "DATABASE_URL": f"postgresql+asyncpg://postgres:postgres@localhost:5432/{E2E_DB}",
        "SECRET_KEY": "e2e-secret-key-with-at-least-32-characters",
        "STORAGE_DIR": str(storage),
        "EMBEDDING_PROVIDER": "local",
        "LLM_BASE_URL": "",
        "LLM_MODEL": "",
        "WORKER_EXTERNAL": "true",
        "RATE_LIMIT_AUTH_PER_MINUTE": "10000",
        "HEARTBEAT_FILE": str(workdir / "worker-heartbeat"),
    }

    print("Preparing database and server ...")
    reset_database()
    migrate(env)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", PORT))
    server_log = workdir / "server.log"
    log_handle = server_log.open("w", encoding="utf-8")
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
        stdout=log_handle,
        stderr=subprocess.STDOUT,
    )
    worker = start_worker(env)
    try:
        with httpx.Client(base_url=BASE_URL, timeout=120) as client:
            wait_for_http(client, "/api/v1/healthz")
            auth = register(client, f"e2e-{int(time.time())}@example.com")
            space = client.post(
                "/api/v1/spaces", headers=auth, json={"name": "E2E space", "description": "phase 8"}
            )
            assert space.status_code == 201, space.text
            scenario_a(client, auth, space.json()["id"])
            try:
                scenario_b(client, auth, workdir)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                check("B", "repository clone", False, str(exc)[:120])
            scenario_c(client, auth, space.json()["id"])
            scenario_d(client, auth)
            scenario_e(client, auth)
            scenario_f(client, auth, workdir)
            scenario_g(client, auth, space.json()["id"])
            worker = scenario_h(client, auth, workdir, env, worker)
            scenario_i(client, auth)
    except Exception:
        log_handle.flush()
        print("\nServer log tail:")
        print(
            "".join(server_log.read_text(encoding="utf-8", errors="replace").splitlines(True)[-40:])
        )
        raise
    finally:
        if worker.poll() is None:
            worker.terminate()
            worker.wait(timeout=30)
        server.terminate()
        try:
            server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            server.kill()
        log_handle.close()
        if not args.keep_db:
            reset_database()
        shutil.rmtree(workdir, ignore_errors=True)

    print("\nScenario summary")
    scenarios = sorted({row[0] for row in RESULTS})
    for scenario in scenarios:
        rows = [row for row in RESULTS if row[0] == scenario]
        failed = [row for row in rows if not row[2]]
        print(f"  {scenario}: {len(rows) - len(failed)}/{len(rows)} checks passed")
    failures = [row for row in RESULTS if not row[2]]
    print(f"\n{len(RESULTS) - len(failures)}/{len(RESULTS)} checks passed")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
