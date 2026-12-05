import os
import tempfile
from pathlib import Path

import psycopg2
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DB = "cortex_test"
ADMIN_DSN = "postgresql://postgres:postgres@localhost:5432/postgres"

# The suite always owns its own database: a DATABASE_URL inherited from the
# shell must never point tests at a real database (the fixtures truncate tables).
os.environ["DATABASE_URL"] = f"postgresql+asyncpg://postgres:postgres@localhost:5432/{TEST_DB}"
os.environ["TEST_DATABASE_URL"] = os.environ["DATABASE_URL"]
os.environ.setdefault("SECRET_KEY", "test-secret-key-with-at-least-32-characters")
os.environ.setdefault("STORAGE_DIR", tempfile.mkdtemp(prefix="cortex-test-"))
os.environ.setdefault("EMBEDDING_PROVIDER", "local")
os.environ.setdefault("LLM_BASE_URL", "")
os.environ.setdefault("LLM_MODEL", "")
os.environ.setdefault("RATE_LIMIT_AUTH_PER_MINUTE", "10000")
os.environ.setdefault("RATE_LIMIT_AI_PER_MINUTE", "10000")
os.environ.setdefault("AI_DAILY_REQUEST_LIMIT", "100000")

from alembic.config import Config  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from alembic import command  # noqa: E402
from app.core.db import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402


def _recreate_database() -> None:
    conn = psycopg2.connect(ADMIN_DSN)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        cur.execute(f"CREATE DATABASE {TEST_DB}")
    conn.close()


def _migrate() -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session", autouse=True)
def prepare_database():
    _recreate_database()
    _migrate()
    yield
    import asyncio

    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(engine.dispose())


@pytest.fixture(autouse=True)
async def clean_tables():
    yield
    from app.services import task_runner
    from app.services.research import runner as research_runner

    await task_runner.drain_tasks()
    await research_runner.drain()
    async with SessionLocal() as session:
        await session.execute(
            text(
                "TRUNCATE users, workspaces, sources, documents, chunks, entities, "
                "chunk_entities, edges, conversations, messages, memory_items, jobs, "
                "memory_records, memory_versions, memory_conflicts, memory_activity, "
                "sync_sources, sync_item_states, source_snapshots, sync_jobs, "
                "document_versions, deletion_tombstones, audit_logs, "
                "github_connections, github_repos, code_symbols, service_tokens, "
                "integration_request_logs, integration_tasks, revoked_tokens CASCADE"
            )
        )
        await session.commit()
    from app.core import ratelimit

    ratelimit._memory.clear()


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
async def auth(client):
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "engineer@example.com",
            "password": "correct-horse-9",
            "display_name": "Ada",
        },
    )
    assert response.status_code == 201, response.text
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
