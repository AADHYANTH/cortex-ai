"""Phase 6 memory and knowledge synchronization: end-to-end behaviour tests.

Everything runs against the real API and PostgreSQL: the memory pipeline
(sensitivity, dedup, conflicts, versions), the sync engine (incremental
folder sync, deletion propagation, jobs) and the dashboard endpoints.
No LLM is needed anywhere.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

# -- helpers -----------------------------------------------------------------


async def remember(client, auth, content: str, **body):
    return await client.post("/api/v1/memories", headers=auth, json={"content": content, **body})


async def list_memories(client, auth, **params) -> list[dict]:
    response = await client.get("/api/v1/memories", headers=auth, params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def make_folder(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "corpus"
    root.mkdir(exist_ok=True)
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


async def make_source(client, auth, connector: str, name: str, config: dict) -> dict:
    response = await client.post(
        "/api/v1/sync/sources",
        headers=auth,
        json={"connector": connector, "name": name, "config": config},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def sync_now(client, auth, source_id: str) -> dict:
    response = await client.post(f"/api/v1/sync/sources/{source_id}/jobs", headers=auth)
    assert response.status_code == 202, response.text
    job = response.json()
    for _ in range(120):
        state = (await client.get(f"/api/v1/sync/jobs/{job['id']}", headers=auth)).json()
        if state["status"] in ("succeeded", "failed", "cancelled"):
            return state
        await asyncio.sleep(0.1)
    raise AssertionError("sync job did not finish")


# -- 1. explicit memory CRUD -------------------------------------------------


@pytest.mark.asyncio
async def test_explicit_memory_creation_and_list(client, auth):
    created = await remember(
        client, auth, "The retrieval stack uses reciprocal rank fusion with k=60."
    )
    assert created.status_code == 201, created.text
    record = created.json()
    assert record["status"] == "active"
    assert record["version"] == 1
    items = await list_memories(client, auth)
    assert any(m["id"] == record["id"] for m in items)


@pytest.mark.asyncio
async def test_everyday_messages_do_not_persist(client, auth):
    for text in ("ok", "thanks!", "yes"):
        await remember(client, auth, text)
    items = await list_memories(client, auth)
    assert all(m["content"].lower() not in ("ok", "thanks!", "yes") for m in items)


@pytest.mark.asyncio
async def test_token_shaped_content_is_rejected(client, auth):
    # Shape matches the sensitive pattern without being a real credential.
    token_like = "sk-test-" + "cortex" * 8
    response = await remember(client, auth, f"The deployment uses {token_like} for CI.")
    assert response.status_code == 422, response.text
    assert "sensitive" in response.json()["detail"].lower()
    items = await list_memories(client, auth, include_deleted="true")
    assert all("sk-test-" not in m["content"] for m in items)


@pytest.mark.asyncio
async def test_password_assignment_is_rejected(client, auth):
    response = await remember(
        client, auth, "For staging, the team uses password=hunter2000 on the vpn."
    )
    assert response.status_code == 422
    items = await list_memories(client, auth, include_deleted="true")
    assert all("hunter2000" not in m["content"] for m in items)


@pytest.mark.asyncio
async def test_duplicate_confirmation_bumps_instead_of_copying(client, auth):
    text = "The team standardises on pnpm for all JavaScript packages."
    first = await remember(client, auth, text)
    assert first.status_code == 201, first.text
    second = await remember(client, auth, text)
    assert second.status_code == 201, second.text
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["confirmed_count"] >= 2
    items = await list_memories(client, auth)
    assert len([m for m in items if m["content"] == text]) == 1


# -- 2. classification -------------------------------------------------------


@pytest.mark.asyncio
async def test_procedural_preference_is_classified(client, auth):
    response = await remember(client, auth, "Always use type hints in new Python modules.")
    assert response.status_code == 201, response.text
    assert response.json()["category"] == "procedural"


@pytest.mark.asyncio
async def test_categories_can_be_set_explicitly(client, auth):
    response = await remember(
        client, auth, "Cortex stores research findings per project.", category="research"
    )
    assert response.status_code == 201
    assert response.json()["category"] == "research"


# -- 3. conflicts, correction, deletion --------------------------------------


@pytest.mark.asyncio
async def test_conflicting_fact_creates_pending_conflict(client, auth):
    old = await remember(client, auth, "The storage layer uses MongoDB for document persistence.")
    assert old.status_code == 201, old.text
    new = await remember(
        client, auth, "The storage layer uses PostgreSQL for document persistence."
    )
    assert new.status_code == 201, new.text
    conflicts = (await client.get("/api/v1/memories/conflicts", headers=auth)).json()
    assert any(
        "MongoDB" in c["old_value"] and "PostgreSQL" in c["new_value"] and c["status"] == "pending"
        for c in conflicts
    ), conflicts


@pytest.mark.asyncio
async def test_conflict_resolution_updates_memory_with_consent(client, auth):
    old = await remember(client, auth, "The ingest cache warms every document nightly.")
    new = await remember(client, auth, "The ingest cache warms only changed documents nightly.")
    assert old.status_code == 201 and new.status_code == 201
    conflicts = (await client.get("/api/v1/memories/conflicts", headers=auth)).json()
    conflict = next(c for c in conflicts if c["status"] == "pending")

    resolved = await client.post(
        f"/api/v1/memories/conflicts/{conflict['id']}/resolve",
        headers=auth,
        json={"resolution": "replace"},
    )
    assert resolved.status_code == 200, resolved.text
    stored = await client.get(f"/api/v1/memories/{old.json()['id']}", headers=auth)
    assert "changed documents" in stored.json()["content"]
    all_conflicts = (
        await client.get(
            "/api/v1/memories/conflicts", headers=auth, params={"pending_only": "false"}
        )
    ).json()
    assert any(c["id"] == conflict["id"] and c["status"] == "resolved" for c in all_conflicts)


@pytest.mark.asyncio
async def test_dismissed_conflict_keeps_existing_memory(client, auth):
    await remember(client, auth, "Alerts go to the on-call email list.")
    await remember(client, auth, "Alerts go to the on-call Slack channel.")
    conflicts = (await client.get("/api/v1/memories/conflicts", headers=auth)).json()
    conflict = next(c for c in conflicts if c["status"] == "pending")
    response = await client.post(
        f"/api/v1/memories/conflicts/{conflict['id']}/dismiss", headers=auth
    )
    assert response.status_code == 200
    assert response.json()["status"] == "dismissed"
    kept = await list_memories(client, auth)
    assert any("email list" in m["content"] for m in kept)


@pytest.mark.asyncio
async def test_correction_versions_memory_history(client, auth):
    created = await remember(client, auth, "Retrieval defaults to hybrid mode with RRF fusion.")
    memory_id = created.json()["id"]
    corrected = await client.patch(
        f"/api/v1/memories/{memory_id}",
        headers=auth,
        json={"content": "Retrieval defaults to hybrid mode with weighted fusion."},
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["version"] == 2
    history = (await client.get(f"/api/v1/memories/{memory_id}/versions", headers=auth)).json()
    assert [h["version"] for h in history] == [2, 1]
    assert any(h["superseded"] for h in history)


@pytest.mark.asyncio
async def test_memory_delete_is_soft_and_hidden(client, auth):
    created = await remember(client, auth, "Quarterly reviews happen every March and September.")
    memory_id = created.json()["id"]
    deleted = await client.delete(f"/api/v1/memories/{memory_id}", headers=auth)
    assert deleted.status_code == 204
    items = await list_memories(client, auth)
    assert all(m["id"] != memory_id for m in items)
    gone = await client.get(f"/api/v1/memories/{memory_id}", headers=auth)
    assert gone.status_code == 200
    assert gone.json()["status"] == "deleted"


@pytest.mark.asyncio
async def test_memory_search_stats_and_export(client, auth):
    await remember(client, auth, "The fusion constant k is set to 60 for reciprocal rank fusion.")
    await remember(client, auth, "Embeddings use a local hash encoder in development.")
    found = await client.get("/api/v1/memories/search", headers=auth, params={"q": "fusion"})
    assert found.status_code == 200
    assert any("fusion" in r["content"].lower() for r in found.json()["results"])
    stats = (await client.get("/api/v1/memories/stats", headers=auth)).json()
    assert stats["total"] >= 2
    exported = await client.get("/api/v1/memories/export", headers=auth)
    assert exported.status_code == 200
    body = exported.json()
    assert body["filename"] == "memory-export.md"
    assert body["content"].startswith("# Memory export")
    assert "## " in body["content"]


@pytest.mark.asyncio
async def test_memory_activity_log_is_appended(client, auth):
    created = await remember(client, auth, "The eval harness runs nightly on the golden set.")
    await client.delete(f"/api/v1/memories/{created.json()['id']}", headers=auth)
    activity = (await client.get("/api/v1/memories/activity", headers=auth)).json()
    actions = [a["action"] for a in activity]
    assert "created" in actions and "deleted" in actions


# -- 4. sync engine ------------------------------------------------------------


@pytest.mark.asyncio
async def test_folder_sync_ingests_files_incrementally(client, auth, tmp_path):
    root = await make_folder(
        tmp_path,
        {
            "overview.md": "# Overview\n\nThe platform synchronises knowledge continuously.",
            "src/app.py": "def main():\n    return 'cortex sync engine'\n",
        },
    )
    source = await make_source(client, auth, "folder", "corpus", {"root": str(root)})
    job = await sync_now(client, auth, source["id"])
    assert job["status"] == "succeeded", job
    assert job["detail"]["added"] == 2, job

    second = await sync_now(client, auth, source["id"])
    assert second["status"] == "succeeded"
    assert second["detail"]["unchanged"] == 2, second
    assert second["detail"]["added"] == 0


@pytest.mark.asyncio
async def test_changed_file_updates_document_and_version_history(client, auth, tmp_path):
    root = await make_folder(tmp_path, {"notes.md": "The cache warms nightly at 02:00 UTC."})
    source = await make_source(client, auth, "folder", "notes", {"root": str(root)})
    await sync_now(client, auth, source["id"])

    (root / "notes.md").write_text("The cache warms hourly at half past the hour.")
    job = await sync_now(client, auth, source["id"])
    assert job["detail"]["added"] + job["detail"]["changed"] >= 1, job

    items = (await client.get(f"/api/v1/sync/sources/{source['id']}/items", headers=auth)).json()
    document_id = next(i["document_id"] for i in items["items"] if i["item_key"] == "notes.md")
    versions = (await client.get(f"/api/v1/documents/{document_id}/versions", headers=auth)).json()
    assert len(versions["versions"]) >= 1
    assert versions["versions"][0]["is_current"] is True


@pytest.mark.asyncio
async def test_deleted_file_propagates_with_tombstone(client, auth, tmp_path):
    root = await make_folder(
        tmp_path, {"gone.md": "This document will be removed from the source."}
    )
    source = await make_source(client, auth, "folder", "vanishing", {"root": str(root)})
    await sync_now(client, auth, source["id"])

    (root / "gone.md").unlink()
    job = await sync_now(client, auth, source["id"])
    assert job["detail"]["deleted"] == 1, job


@pytest.mark.asyncio
async def test_hidden_and_credential_files_are_skipped(client, auth, tmp_path):
    root = await make_folder(
        tmp_path,
        {
            "readme.md": "Public documentation for the connector.",
            ".env": "PLACEHOLDER_VALUE_FOR_SENSITIVE_FILE_TEST=1",
            "id_rsa": "-----BEGIN TEST KEY-----",
        },
    )
    source = await make_source(client, auth, "folder", "guarded", {"root": str(root)})
    job = await sync_now(client, auth, source["id"])
    assert job["detail"]["added"] == 1, job
    items = (await client.get(f"/api/v1/sync/sources/{source['id']}/items", headers=auth)).json()
    assert [i["item_key"] for i in items["items"]] == ["readme.md"]


@pytest.mark.asyncio
async def test_symlink_escape_is_not_followed(client, auth, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("This file lives outside the approved root.")
    root = await make_folder(tmp_path, {"inside.md": "Content inside the approved root."})
    try:
        (root / "escape.md").symlink_to(outside / "secret.md")
    except OSError:
        (root / "plain.md").write_text("Fallback content when symlinks are unavailable.")
    source = await make_source(client, auth, "folder", "symlink-guard", {"root": str(root)})
    job = await sync_now(client, auth, source["id"])
    items = (await client.get(f"/api/v1/sync/sources/{source['id']}/items", headers=auth)).json()
    keys = [i["item_key"] for i in items["items"]]
    assert "escape.md" not in keys
    assert job["status"] == "succeeded"


@pytest.mark.asyncio
async def test_git_connector_requires_https(client, auth):
    response = await client.post(
        "/api/v1/sync/sources",
        headers=auth,
        json={
            "connector": "git",
            "name": "insecure",
            "config": {"repo_url": "git@github.com:org/repo.git"},
        },
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_source_deletion_blocks_queued_jobs(client, auth, tmp_path):
    root = await make_folder(tmp_path, {"a.md": "First document for deletion test."})
    source = await make_source(client, auth, "folder", "shortlived", {"root": str(root)})
    job = await sync_now(client, auth, source["id"])
    assert job["status"] == "succeeded"
    deleted = await client.delete(f"/api/v1/sync/sources/{source['id']}", headers=auth)
    assert deleted.status_code == 204
    blocked = await client.post(f"/api/v1/sync/sources/{source['id']}/jobs", headers=auth)
    assert blocked.status_code == 409


@pytest.mark.asyncio
async def test_job_history_records_attempts(client, auth, tmp_path):
    root = await make_folder(tmp_path, {"doc.md": "Another small document."})
    source = await make_source(client, auth, "folder", "history", {"root": str(root)})
    await sync_now(client, auth, source["id"])
    jobs = (await client.get("/api/v1/sync/jobs", headers=auth)).json()
    assert jobs
    assert all(j["attempt"] >= 1 for j in jobs if j["status"] == "succeeded")


@pytest.mark.asyncio
async def test_permission_isolation_for_memories_and_sources(client, auth):
    await remember(client, auth, "Private fact: the fusion constant is 60 in this workspace.")
    other = await client.post(
        "/api/v1/auth/register",
        json={"email": "memory-other@example.com", "password": "correct-horse-9"},
    )
    assert other.status_code == 201, other.text
    other_auth = {"Authorization": f"Bearer {other.json()['access_token']}"}
    response = await client.get("/api/v1/memories", headers=other_auth)
    assert response.status_code == 200
    assert response.json() == []
    sources = await client.get("/api/v1/sync/sources", headers=other_auth)
    assert sources.status_code == 200
    assert sources.json() == []


@pytest.mark.asyncio
async def test_folder_connector_requires_root(client, auth):
    response = await client.post(
        "/api/v1/sync/sources",
        headers=auth,
        json={"connector": "folder", "name": "no-root", "config": {}},
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_sync_error_marks_source_failed(client, auth, tmp_path):
    source = await make_source(
        client, auth, "folder", "missing-root", {"root": str(tmp_path / "nope")}
    )
    job = await sync_now(client, auth, source["id"])
    assert job["status"] == "failed"
    detail = (await client.get(f"/api/v1/sync/sources/{source['id']}", headers=auth)).json()
    assert detail["status"] == "error"
