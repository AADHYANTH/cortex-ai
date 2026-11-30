DOC = """# Cortex retrieval design

Cortex hybrid search fuses pgvector cosine similarity with PostgreSQL full text
ranking using reciprocal rank fusion and a constant of sixty.

## Citations

Every generated answer must cite the chunk identifiers that supported it. The API
discards citations that are not present in the retrieved context.

## Security

Uploaded files are scanned for private keys before indexing. Filenames such as
.env are rejected outright.
"""


async def _upload(client, auth, name="design.md", content=DOC, mime="text/markdown"):
    return await client.post(
        "/api/v1/documents",
        headers=auth,
        files={"file": (name, content.encode(), mime)},
    )


async def test_auth_flow_and_protected_routes(client):
    assert (await client.get("/api/v1/stats")).status_code == 401
    registered = await client.post(
        "/api/v1/auth/register",
        json={"email": "ada@example.com", "password": "correct-horse-9", "display_name": "Ada"},
    )
    assert registered.status_code == 201
    tokens = registered.json()
    me = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
    )
    assert me.status_code == 200
    assert me.json()["email"] == "ada@example.com"
    refreshed = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert refreshed.status_code == 200
    bad = await client.post(
        "/api/v1/auth/login", json={"email": "ada@example.com", "password": "wrong-password"}
    )
    assert bad.status_code == 401


async def test_duplicate_registration_rejected(client):
    payload = {"email": "dup@example.com", "password": "correct-horse-9"}
    assert (await client.post("/api/v1/auth/register", json=payload)).status_code == 201
    assert (await client.post("/api/v1/auth/register", json=payload)).status_code == 409


async def test_ingest_search_and_chat_with_citations(client, auth):
    uploaded = await _upload(client, auth)
    assert uploaded.status_code == 201, uploaded.text
    document = uploaded.json()
    assert document["status"] == "ready"
    assert document["chunk_count"] >= 2

    listing = await client.get("/api/v1/documents", headers=auth)
    assert listing.status_code == 200
    assert listing.json()[0]["id"] == document["id"]

    chunks = await client.get(f"/api/v1/documents/{document['id']}/chunks", headers=auth)
    assert chunks.status_code == 200
    assert len(chunks.json()) == document["chunk_count"]

    search = await client.post(
        "/api/v1/search",
        headers=auth,
        json={"query": "reciprocal rank fusion vector keyword", "limit": 5},
    )
    assert search.status_code == 200, search.text
    hits = search.json()["results"]
    assert hits
    assert hits[0]["document_id"] == document["id"]
    assert "fusion" in hits[0]["snippet"].lower() or "rank" in hits[0]["snippet"].lower()

    chat = await client.post(
        "/api/v1/chat",
        headers=auth,
        json={"question": "How does Cortex combine vector and keyword search?"},
    )
    assert chat.status_code == 200, chat.text
    body = chat.json()
    assert body["mode"] == "extractive"
    assert body["citations"], "answer must carry citations"
    chunk_ids = {c["id"] for c in chunks.json()}
    for citation in body["citations"]:
        assert citation["chunk_id"] in chunk_ids
        assert citation["document_id"] == document["id"]

    history = await client.get(
        f"/api/v1/conversations/{body['conversation_id']}/messages", headers=auth
    )
    assert history.status_code == 200
    assert [m["role"] for m in history.json()] == ["user", "assistant"]

    export = await client.get(f"/api/v1/documents/{document['id']}/export", headers=auth)
    assert export.status_code == 200
    assert export.json()["document"]["provenance"]["content_sha256"]
    assert len(export.json()["chunks"]) == document["chunk_count"]


async def test_secret_files_are_rejected(client, auth):
    env = await _upload(client, auth, name=".env", content="API_KEY=super-secret-value")
    assert env.status_code == 422
    fake_key = "sk-" + "abcdefghijklmnopqrstuvwxyz123456"
    keyfile = await _upload(client, auth, name="notes.txt", content=f"token: {fake_key}")
    assert keyfile.status_code == 422
    assert "secret" in keyfile.json()["detail"]["message"].lower()
    listing = await client.get("/api/v1/documents?status_filter=ready", headers=auth)
    assert listing.json() == []


async def test_duplicate_upload_returns_conflict(client, auth):
    first = await _upload(client, auth)
    assert first.status_code == 201
    second = await _upload(client, auth)
    assert second.status_code == 409
    assert second.json()["detail"]["document_id"] == first.json()["id"]


async def test_tenants_cannot_read_each_other(client, auth):
    uploaded = await _upload(client, auth)
    doc_id = uploaded.json()["id"]
    other = await client.post(
        "/api/v1/auth/register",
        json={"email": "other@example.com", "password": "correct-horse-9"},
    )
    other_auth = {"Authorization": f"Bearer {other.json()['access_token']}"}
    assert (await client.get(f"/api/v1/documents/{doc_id}", headers=other_auth)).status_code == 404
    search = await client.post(
        "/api/v1/search", headers=other_auth, json={"query": "reciprocal rank fusion"}
    )
    assert search.json()["results"] == []


async def test_graph_memory_and_deletion(client, auth):
    await _upload(client, auth)
    graph = await client.get("/api/v1/graph", headers=auth)
    assert graph.status_code == 200
    names = {n["name"] for n in graph.json()["nodes"]}
    assert "Cortex AI" in names or "pgvector" in names
    assert graph.json()["edges"]

    created = await client.post(
        "/api/v1/memory", headers=auth, json={"content": "Prefer Postgres for new services."}
    )
    assert created.status_code == 201
    items = await client.get("/api/v1/memory", headers=auth)
    assert items.json()[0]["content"].startswith("Prefer Postgres")
    assert (
        await client.delete(f"/api/v1/memory/{created.json()['id']}", headers=auth)
    ).status_code == 204

    document = (await client.get("/api/v1/documents", headers=auth)).json()[0]
    deleted = await client.delete(f"/api/v1/documents/{document['id']}", headers=auth)
    assert deleted.status_code == 204
    assert (await client.get("/api/v1/documents", headers=auth)).json() == []
    search = await client.post("/api/v1/search", headers=auth, json={"query": "citations"})
    assert search.json()["results"] == []


async def test_pdf_and_code_ingestion_paths(client, auth):
    import pymupdf

    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Kubernetes readiness probes guard rolling deployments.")
    data = pdf.tobytes()
    uploaded = await client.post(
        "/api/v1/documents",
        headers=auth,
        files={"file": ("ops.pdf", data, "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["page_count"] == 1

    code = await _upload(
        client,
        auth,
        name="retrieval.py",
        content="def hybrid_search(query):\n    return query\n",
        mime="text/x-python",
    )
    assert code.status_code == 201
    assert code.json()["metadata"]["parser_kind"] == "code"


async def test_health_and_ready(client):
    assert (await client.get("/api/v1/healthz")).json()["status"] == "ok"
    ready = await client.get("/api/v1/readyz")
    assert ready.json()["checks"]["vector_extension"] is True
