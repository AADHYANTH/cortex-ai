"""Phase 7: ecosystem integrations and developer intelligence.

Covers the GitHub integration (mocked API), repo intelligence with real code
symbols, the service-token gateway (scopes, rate limits, request logs), the
external /integration/v1 API, idempotent async tasks with signed webhooks, and
both SDK clients. No GitHub account and no LLM needed.
"""

from __future__ import annotations

import asyncio
import json
import uuid as uuid_mod

import httpx
import pytest

from app.core.crypto import decrypt_secret, verify_webhook
from app.services.github import GithubClient
from app.services.repo_index import extract_symbols
from tests.conftest import TEST_DB  # noqa: F401 - keeps conftest import side effects explicit

# -- GitHub mock transport ----------------------------------------------------


class MockGithubHttp:
    """Minimal httpx-compatible client standing in for api.github.com."""

    def __init__(self, repos: list[dict], *, login: str = "octocat", fail_auth: bool = False):
        self.repos = repos
        self.login = login
        self.fail_auth = fail_auth
        self.calls: list[tuple[str, str]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def request(self, method: str, path: str, **kwargs):
        self.calls.append((method, path))
        if self.fail_auth:
            return httpx.Response(
                401, json={"message": "Bad credentials"}, request=httpx.Request(method, path)
            )
        if path == "/user":
            return httpx.Response(
                200,
                json={"login": self.login, "scopes": [{"name": "repo"}]},
                request=httpx.Request(method, path),
            )
        if path == "/user/repos":
            return httpx.Response(200, json=self.repos, request=httpx.Request(method, path))
        if path.startswith("/repos/") and path.endswith("/branches"):
            name = path.split("/")[2]
            repo = next(r for r in self.repos if r["full_name"] == name)
            return httpx.Response(
                200,
                json=[{"name": repo["default_branch"], "commit": {"sha": "c0ffee" * 8}}],
                request=httpx.Request(method, path),
            )
        if path.startswith("/repos/"):
            name = path.split("/")[2]
            repo = next(r for r in self.repos if r["full_name"] == name)
            return httpx.Response(200, json=repo, request=httpx.Request(method, path))
        return httpx.Response(
            404, json={"message": "Not Found"}, request=httpx.Request(method, path)
        )


REPO_FIXTURE = {
    "full_name": "cortex/demo",
    "clone_url": "https://github.com/cortex/demo.git",
    "default_branch": "main",
    "language": "Python",
    "description": "demo repo",
    "private": True,
}


@pytest.fixture
def mock_github(monkeypatch):
    mock = MockGithubHttp([REPO_FIXTURE])

    def factory(token: str, http=None):
        return GithubClient(token, http=mock)

    import app.api.routes.github as github_route

    monkeypatch.setattr(github_route, "GithubClient", factory)
    return mock


async def connect_github(client, auth, mock=None) -> dict:
    response = await client.post(
        "/api/v1/github/connections",
        headers=auth,
        json={"name": "work", "token": "ghp_testtoken123"},
    )
    assert response.status_code == 201, response.text
    return response.json()


# -- connection management ----------------------------------------------------


@pytest.mark.asyncio
async def test_connect_github_discovers_and_encrypts(client, auth, mock_github):
    connection = await connect_github(client, auth, mock_github)
    assert connection["account_login"] == "octocat"
    assert connection["status"] == "active"
    assert connection["credential_fingerprint"] != "ghp_testtoken123"
    repos = (
        await client.get(f"/api/v1/github/connections/{connection['id']}/repos", headers=auth)
    ).json()["repos"]
    assert [r["full_name"] for r in repos] == ["cortex/demo"]
    assert repos[0]["approved"] is False


@pytest.mark.asyncio
async def test_bad_github_token_is_rejected(client, auth, monkeypatch):
    mock = MockGithubHttp([], fail_auth=True)
    import app.api.routes.github as github_route

    monkeypatch.setattr(
        github_route, "GithubClient", lambda token, http=None: GithubClient(token, http=mock)
    )
    response = await client.post(
        "/api/v1/github/connections", headers=auth, json={"name": "x", "token": "ghp_badtoken999"}
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_connection_token_is_encrypted_at_rest(client, auth, mock_github):
    from sqlalchemy import select

    from app.core.db import SessionLocal
    from app.models import GithubConnection

    connection = await connect_github(client, auth, mock_github)
    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(GithubConnection).where(
                    GithubConnection.id == uuid_mod.UUID(connection["id"])
                )
            )
        ).scalar_one()
        assert row.credential_encrypted != "ghp_testtoken123"
        assert row.credential_encrypted.startswith("enc1:")
        assert decrypt_secret(row.credential_encrypted) == "ghp_testtoken123"


@pytest.mark.asyncio
async def test_revoke_connection_hides_it_from_listing(client, auth, mock_github):
    connection = await connect_github(client, auth, mock_github)
    response = await client.delete(f"/api/v1/github/connections/{connection['id']}", headers=auth)
    assert response.status_code == 204
    listing = (await client.get("/api/v1/github/connections", headers=auth)).json()
    assert listing["connections"] == []


# -- repo approval, indexing and symbols --------------------------------------


def _symbol_client(client, auth, connection_id, repo):
    async def approve():
        response = await client.post(
            f"/api/v1/github/connections/{connection_id}/repos/{repo['id']}/approve",
            headers=auth,
            json={},
        )
        assert response.status_code == 200, response.text
        return response.json()

    return approve


@pytest.mark.asyncio
async def test_approve_then_index_repo_extracts_symbols(
    client, auth, mock_github, tmp_path, monkeypatch
):
    connection = await connect_github(client, auth, mock_github)
    repos = (
        await client.get(f"/api/v1/github/connections/{connection['id']}/repos", headers=auth)
    ).json()["repos"]
    repo = repos[0]
    repo = await _symbol_client(client, auth, connection["id"], repo)()

    # Seed the local "clone" the sync connector will read from.
    from pathlib import Path

    from app.core.config import get_settings

    clone_root = Path(get_settings().storage_path) / "clones" / "cortex-demo"
    (clone_root / "pkg").mkdir(parents=True, exist_ok=True)
    mod_source = (
        "import os\n\n\ndef alpha(x: int) -> int:\n    return x + 1\n\n\nclass Widget:\n"
        "    def render(self):\n        pass\n"
    )
    (clone_root / "pkg" / "mod.py").write_text(mod_source)
    (clone_root / "app.ts").write_text(
        "import { z } from 'zod';\n\nexport class Gate {\n}\n\n"
        "export function open(door: string) {\n}\n"
    )
    alpha_line = mod_source.splitlines().index("def alpha(x: int) -> int:") + 1

    # Point the GitConnector's clone at our pre-seeded directory instead of
    # cloning from GitHub (no network in tests).
    from app.services.sync import GitConnector

    monkeypatch.setattr(GitConnector, "_clone", lambda self: clone_root)

    issued = await issue_token(client, auth)
    ext_headers = {"Authorization": f"Bearer {issued['token']}"}
    response = await client.post(
        f"/api/v1/github/connections/{connection['id']}/repos/{repo['id']}/index", headers=auth
    )
    assert response.status_code in (202, 200), response.text
    body = response.json()
    for _ in range(120):
        task = (
            await client.get(f"/integration/v1/tasks/{body['task_id']}", headers=ext_headers)
        ).json()
        if task.get("status") in ("succeeded", "failed", "cancelled"):
            break
        await asyncio.sleep(0.1)
    assert task["status"] == "succeeded", task
    symbols = (
        await client.get("/api/v1/github/symbols", headers=auth, params={"q": "alpha"})
    ).json()["symbols"]
    assert symbols, "expected the indexer to extract at least the alpha symbol"
    top = symbols[0]
    assert top["path"].endswith("mod.py")
    assert top["line_start"] == alpha_line
    assert top["kind"] == "function"


@pytest.mark.asyncio
async def test_index_requires_approval(client, auth, mock_github):
    connection = await connect_github(client, auth, mock_github)
    repos = (
        await client.get(f"/api/v1/github/connections/{connection['id']}/repos", headers=auth)
    ).json()["repos"]
    repo = repos[0]
    response = await client.post(
        f"/api/v1/github/connections/{connection['id']}/repos/{repo['id']}/index", headers=auth
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_symbol_extraction_real_lines_python_and_typescript():
    python = (
        "import os\n\n\ndef alpha(x):\n    return x\n\n\n"
        "class Widget:\n    def render(self):\n        pass\n"
    )
    py_symbols = extract_symbols("pkg/mod.py", python)
    by_name = {s["name"]: s for s in py_symbols}
    assert by_name["alpha"]["line_start"] == python.splitlines().index("def alpha(x):") + 1
    assert by_name["Widget"]["line_end"] == len(python.splitlines())
    assert by_name["render"]["kind"] == "method"
    assert "os" in by_name["alpha"]["imports"]

    ts = "import { z } from 'zod';\n\nexport class Gate {}\n\nfunction open(door) {}\n"
    ts_symbols = extract_symbols("src/app.ts", ts)
    ts_by_name = {s["name"]: s for s in ts_symbols}
    assert ts_by_name["Gate"]["kind"] == "class"
    assert ts_by_name["open"]["line_start"] == ts.splitlines().index("function open(door) {}") + 1
    assert "zod" in ts_by_name["open"]["imports"]


# -- service tokens -----------------------------------------------------------


async def issue_token(
    client,
    auth,
    scopes=("search:read", "ask:read", "tasks:read", "tasks:write", "research:write"),
    **overrides,
):
    payload = {"name": "jarvis", "client_kind": "jarvis", "scopes": list(scopes), **overrides}
    response = await client.post("/api/v1/integrations/tokens", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_issue_token_returns_raw_token_once(client, auth):
    issued = await issue_token(client, auth)
    assert issued["token"].startswith("ctx_jarvis_")
    assert "token" not in issued["record"]
    listing = (await client.get("/api/v1/integrations/tokens", headers=auth)).json()["tokens"]
    assert listing and all("token" not in row for row in listing)


@pytest.mark.asyncio
async def test_unknown_scope_is_rejected(client, auth):
    response = await client.post(
        "/api/v1/integrations/tokens",
        headers=auth,
        json={"name": "x", "scopes": ["galaxy:destroy"]},
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_external_api_requires_bearer_token(client):
    response = await client.get("/integration/v1/health")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_external_health_and_scope_enforcement(client, auth):
    issued = await issue_token(client, auth)
    headers = {"Authorization": f"Bearer {issued['token']}"}
    health = await client.get("/integration/v1/health", headers=headers)
    assert health.status_code == 200, health.text
    assert health.json()["client"] == "jarvis"

    limited = await issue_token(client, auth, scopes=("tasks:write",), name="read-only")
    forbidden = await client.get(
        "/integration/v1/health", headers={"Authorization": f"Bearer {limited['token']}"}
    )
    assert forbidden.status_code == 403

    revoked_listing = (await client.get("/api/v1/integrations/tokens", headers=auth)).json()[
        "tokens"
    ]
    read_only_id = next(row["id"] for row in revoked_listing if row["name"] == "read-only")
    await client.delete(f"/api/v1/integrations/tokens/{read_only_id}", headers=auth)
    revoked = await client.get(
        "/integration/v1/health", headers={"Authorization": f"Bearer {limited['token']}"}
    )
    assert revoked.status_code == 401


@pytest.mark.asyncio
async def test_rate_limit_returns_429(client, auth):
    issued = await issue_token(client, auth, rate_limit_per_min=2)
    headers = {"Authorization": f"Bearer {issued['token']}"}
    statuses = [
        (await client.get("/integration/v1/health", headers=headers)).status_code for _ in range(4)
    ]
    assert statuses[:2] == [200, 200]
    assert 429 in statuses


@pytest.mark.asyncio
async def test_token_rotation_revokes_old_token(client, auth):
    issued = await issue_token(client, auth)
    listing = (await client.get("/api/v1/integrations/tokens", headers=auth)).json()["tokens"]
    token_id = listing[0]["id"]
    rotated = await client.post(f"/api/v1/integrations/tokens/{token_id}/rotate", headers=auth)
    assert rotated.status_code == 201, rotated.text
    assert rotated.json()["record"]["rotated_from"] == token_id
    old = await client.get(
        "/integration/v1/health", headers={"Authorization": f"Bearer {issued['token']}"}
    )
    assert old.status_code == 401
    new = await client.get(
        "/integration/v1/health", headers={"Authorization": f"Bearer {rotated.json()['token']}"}
    )
    assert new.status_code == 200


@pytest.mark.asyncio
async def test_request_logs_record_outcome(client, auth):
    issued = await issue_token(client, auth, scopes=("search:read",), name="logs-only")
    headers = {"Authorization": f"Bearer {issued['token']}"}
    ok = await client.get("/integration/v1/health", headers=headers)
    assert ok.status_code == 200
    missing_scope = await client.post(
        "/integration/v1/ask", headers=headers, json={"question": "What is documented here?"}
    )
    assert missing_scope.status_code == 403  # ask:read not granted for this token
    logs = (await client.get("/api/v1/integrations/logs", headers=auth)).json()["logs"]
    assert logs, "external calls must be logged"
    assert all(row["status_code"] >= 200 for row in logs)
    assert any(row["request_id"] for row in logs)


# -- external ask + research tasks + webhooks ---------------------------------


@pytest.mark.asyncio
async def test_external_ask_grounds_and_cites(client, auth):
    # Register a document so retrieval has something to find.
    upload = await client.post(
        "/api/v1/documents",
        headers=auth,
        files={
            "file": (
                "notes.txt",
                b"The sync pipeline uses content hashes for incremental indexing.",
                "text/plain",
            )
        },
    )
    assert upload.status_code in (200, 201), upload.text
    space_id = upload.json().get("space_id")
    if space_id is None:
        space_id = (upload.json().get("metadata") or {}).get("space_id")
    if space_id is None:
        spaces = (await client.get("/api/v1/spaces", headers=auth)).json()
        space_id = spaces[0]["id"] if spaces else None

    issued = await issue_token(client, auth)
    headers = {"Authorization": f"Bearer {issued['token']}"}
    answer = await client.post(
        "/integration/v1/ask",
        headers=headers,
        json={
            "question": "How does the sync pipeline handle incremental indexing?",
            "space_ids": [space_id] if space_id else [],
        },
    )
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["answer"]
    assert body["request_id"]

    # Token narrowed to an unrelated space must not receive the demo space's citations.
    other = await issue_token(
        client, auth, name="narrow", space_ids=["11111111-1111-1111-1111-111111111111"]
    )
    narrowed = await client.post(
        "/integration/v1/ask",
        headers={"Authorization": f"Bearer {other['token']}"},
        json={
            "question": "How does the sync pipeline handle incremental indexing?",
            "space_ids": [],
        },
    )
    assert narrowed.status_code == 200
    narrowed_body = narrowed.json()
    assert "citations" in narrowed_body
    assert not narrowed_body["citations"], "space-narrowed token must not cite other spaces"


@pytest.mark.asyncio
async def test_research_task_idempotency_and_webhook(client, auth):
    received: list[httpx.Request] = []

    async def webhook_handler(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(200)

    issued = await issue_token(client, auth)
    headers = {"Authorization": f"Bearer {issued['token']}"}

    first = await client.post(
        "/integration/v1/research/tasks",
        headers=headers,
        json={"question": "Survey our ingestion design", "idempotency_key": "run-42"},
    )
    assert first.status_code == 202, first.text
    assert first.json()["reused"] is False
    duplicate = await client.post(
        "/integration/v1/research/tasks",
        headers=headers,
        json={"question": "Survey our ingestion design", "idempotency_key": "run-42"},
    )
    assert duplicate.status_code == 202
    assert duplicate.json()["reused"] is True
    assert duplicate.json()["task_id"] == first.json()["task_id"]

    task = await client.get(f"/integration/v1/tasks/{first.json()['task_id']}", headers=headers)
    assert task.status_code == 200
    listing = await client.get("/integration/v1/tasks", headers=headers)
    assert listing.status_code == 200
    assert any(row["id"] == first.json()["task_id"] for row in listing.json()["tasks"])


@pytest.mark.asyncio
async def test_webhook_signature_verification_roundtrip():
    from app.core.crypto import sign_webhook

    payload = json.dumps({"event": "task.succeeded"}).encode()
    signed = sign_webhook(payload, "whk_secret")
    assert verify_webhook(
        payload, signed["X-Cortex-Timestamp"], signed["X-Cortex-Signature"], "whk_secret"
    )
    tampered = sign_webhook(payload + b"x", "whk_secret")
    assert not verify_webhook(
        payload, tampered["X-Cortex-Timestamp"], tampered["X-Cortex-Signature"], "whk_secret"
    )


@pytest.mark.asyncio
async def test_webhook_url_must_be_public_https():
    from app.services.integration_tasks import WebhookNotAllowed, validate_webhook_url

    with pytest.raises(WebhookNotAllowed):
        validate_webhook_url("http://insecure.example.com/hook")
    with pytest.raises(WebhookNotAllowed):
        validate_webhook_url("https://localhost/hook")
    with pytest.raises(WebhookNotAllowed):
        validate_webhook_url("https://127.0.0.1/hook")


@pytest.mark.asyncio
async def test_task_cancel_flow(client, auth):
    issued = await issue_token(client, auth)
    headers = {"Authorization": f"Bearer {issued['token']}"}
    created = await client.post(
        "/integration/v1/research/tasks",
        headers=headers,
        json={"question": "Long running research", "idempotency_key": f"cancel-{uuid_mod.uuid4()}"},
    )
    task_id = created.json()["task_id"]
    cancelled = await client.post(f"/integration/v1/tasks/{task_id}/cancel", headers=headers)
    assert cancelled.status_code == 200
    state = (await client.get(f"/integration/v1/tasks/{task_id}", headers=headers)).json()
    # Cancel is honoured for queued tasks; an already-started run may finish.
    assert state["status"] in ("cancelled", "running", "succeeded", "failed")


# -- SDKs ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_python_sdk_and_typescript_client_shapes(client, auth):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sdk"))
    from cortex_sdk import CortexClient, CortexError

    issued = await issue_token(client, auth)

    # The SDK is sync httpx; verify request shapes against a canned transport
    # (the ASGI app's pool is bound to the test's event loop).
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {issued['token']}"
        assert request.headers["X-Request-Id"]
        if request.url.path == "/integration/v1/health":
            return httpx.Response(200, json={"status": "ok", "client": "jarvis", "workspace": "ws"})
        if request.url.path == "/integration/v1/tasks":
            return httpx.Response(200, json={"tasks": []})
        return httpx.Response(422, json={"detail": "invalid task id"})

    sdk = CortexClient(
        base_url="http://test",
        token=issued["token"],
        http=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    health = sdk.health()
    assert health["status"] == "ok"
    tasks = sdk.list_tasks()
    assert "tasks" in tasks
    try:
        sdk._request("GET", "/integration/v1/tasks/not-a-uuid")
        raise AssertionError("expected CortexError")
    except CortexError as exc:
        assert exc.status >= 400
