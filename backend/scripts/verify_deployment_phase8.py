"""Phase 8 scenario J: deployment readiness and graceful shutdown.

Verifies the documented deployment path natively on the local host:

1. ``docker compose config`` accepts the deployment manifest.
2. All container images build (``docker compose build``).
3. API + worker start together; ``/readyz`` reports ready with a fresh worker
   heartbeat (``REQUIRE_WORKER=true``).
4. SIGTERM to the API and the worker each exit cleanly within the grace period.
5. The web production build (``.next/BUILD_ID``) exists for the web image.

Container *startup* is not attempted here: some hosts (including CI sandboxes
with a threaded cgroup v2 hierarchy) refuse to create container tasks. Run
``docker compose up`` wherever that is supported; this script reports whether
the images and manifest are deployable either way.

    python scripts/verify_deployment_phase8.py
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import psycopg2

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parent
DEPLOY_DB = "cortex_deploy"
ADMIN_DSN = "postgresql://postgres:postgres@localhost:5432/postgres"
PORT = 8012
BASE_URL = f"http://127.0.0.1:{PORT}"
failures: list[str] = []


def check(label: str, passed: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if passed else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not passed:
        failures.append(label)


def reset_database() -> None:
    conn = psycopg2.connect(ADMIN_DSN)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {DEPLOY_DB} WITH (FORCE)")
        cur.execute(f"CREATE DATABASE {DEPLOY_DB}")
    conn.close()


def terminate(process: subprocess.Popen, grace: float = 30.0) -> tuple[int, float]:
    started = time.monotonic()
    process.send_signal(signal.SIGTERM)
    try:
        process.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)
    return process.returncode, time.monotonic() - started


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="cortex-deploy-"))
    storage = workdir / "storage"
    storage.mkdir()
    reset_database()
    env = {
        **os.environ,
        "DATABASE_URL": f"postgresql+asyncpg://postgres:postgres@localhost:5432/{DEPLOY_DB}",
        "STORAGE_DIR": str(storage),
        "REQUIRE_WORKER": "true",
        "WORKER_HEARTBEAT_SECONDS": "5",
        "APP_ENV": "test",
    }
    print("Scenario J — Deployment")
    config = subprocess.run(
        ["docker", "compose", "config", "-q"], cwd=REPO_DIR, capture_output=True
    )
    check("compose manifest is valid", config.returncode == 0, config.stderr.decode()[:120])

    build = subprocess.run(
        ["docker", "compose", "build"], cwd=REPO_DIR, capture_output=True, env=os.environ
    )
    check("container images build", build.returncode == 0, build.stderr.decode()[-160:])

    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=env,
        check=True,
        capture_output=True,
    )
    worker = subprocess.Popen(
        [sys.executable, "scripts/worker.py"],
        cwd=BACKEND_DIR,
        env=env,
        stdout=(workdir / "worker.log").open("w"),
        stderr=subprocess.STDOUT,
    )
    api = subprocess.Popen(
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
        stdout=(workdir / "api.log").open("w"),
        stderr=subprocess.STDOUT,
    )
    try:
        with httpx.Client(base_url=BASE_URL, timeout=60) as client:
            ready = None
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                try:
                    response = client.get("/api/v1/readyz")
                except httpx.HTTPError:
                    time.sleep(0.3)
                    continue
                if response.status_code == 200:
                    ready = response.json()
                    break
                time.sleep(0.3)
            checks = (ready or {}).get("checks", {})
            check("API reports healthy", client.get("/api/v1/healthz").status_code == 200)
            check("readiness includes database", checks.get("database", {}).get("ok") is True)
            check("readiness includes vector extension", checks.get("vector_extension") is True)
            worker_check = checks.get("worker", {})
            check(
                "readiness sees a live worker heartbeat",
                worker_check.get("ok") is True,
                json.dumps(worker_check),
            )
        api_code, api_seconds = terminate(api)
        # uvicorn re-raises the captured signal after its graceful shutdown, so
        # termination by SIGTERM is the expected clean outcome.
        check(
            "API shuts down gracefully on SIGTERM",
            api_code in (0, -signal.SIGTERM),
            f"exit {api_code} in {api_seconds:.1f}s",
        )
        worker_code, worker_seconds = terminate(worker)
        check(
            "worker shuts down cleanly on SIGTERM",
            worker_code == 0,
            f"exit {worker_code} in {worker_seconds:.1f}s",
        )
    finally:
        for process in (api, worker):
            if process.poll() is None:
                process.kill()
        shutil.rmtree(workdir, ignore_errors=True)
        reset_database()

    dist = REPO_DIR / ".next-deploy"
    build = subprocess.run(
        ["npx", "next", "build"],
        cwd=REPO_DIR,
        capture_output=True,
        env={**os.environ, "NEXT_DIST_DIR": dist.name},
    )
    check(
        "web production build succeeds",
        build.returncode == 0 and (dist / "BUILD_ID").exists(),
        (build.stderr.decode() or "")[-160:],
    )
    shutil.rmtree(dist, ignore_errors=True)
    print(f"summary: {'FAIL' if failures else 'PASS'} ({len(failures)} failed)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
