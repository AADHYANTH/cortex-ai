import time

from sqlalchemy import select

from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models import Chunk, ChunkEntity, Document, Edge, EdgeEvidence, Entity, User

GRAPH_DOC = """# Cortex architecture

Cortex is built with FastAPI and PostgreSQL.
The API uses SQLAlchemy for persistence.
FastAPI depends on Pydantic.
Retrieval uses pgvector hybrid search.
PyMuPDF implements page extraction for scanned PDFs.
Cortex contradicts the legacy search design.
`parse_document()` handles DOCX files and exposes GET /api/v1/documents.
INC-2041 blocked the release of Cortex.
"""

PRIVATE_DOC = """# Compensation

FastAPI depends on SecretVault in the private deployment.
SEC-42 is derived from INC-2041.
The staff engineer base salary is 245000 USD per year.
"""


async def _upload(client, auth, name="architecture.md", content=GRAPH_DOC, **form):
    response = await client.post(
        "/api/v1/documents",
        headers=auth,
        files={"file": (name, content.encode(), "text/markdown")},
        data=form or None,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _member(client, owner_auth, email="member@example.com"):
    async with SessionLocal() as session:
        user = User(
            email=email,
            display_name="Member",
            password_hash=hash_password("member-pass-9"),
        )
        session.add(user)
        await session.flush()
        user_id = user.id
        await session.commit()
    added = await client.post(
        "/api/v1/workspace/members", headers=owner_auth, json={"user_id": str(user_id)}
    )
    assert added.status_code == 201, added.text
    login = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "member-pass-9"}
    )
    assert login.status_code == 200, login.text
    return user_id, {"Authorization": f"Bearer {login.json()['access_token']}"}


async def _graph(client, auth, **params):
    response = await client.get("/api/v1/graph", headers=auth, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _node(body, name):
    return next((node for node in body["nodes"] if node["name"] == name), None)


def _edge_between(body, source_id, target_id):
    return next(
        (
            edge
            for edge in body["edges"]
            if edge["source"] == source_id and edge["target"] == target_id
        ),
        None,
    )


async def test_typed_nodes_and_confirmed_provenance(client, auth):
    document = await _upload(client, auth)
    body = await _graph(client, auth)

    kinds = {node["name"]: node["kind"] for node in body["nodes"]}
    assert kinds["Cortex AI"] == "project"
    assert kinds["FastAPI"] == "technology"
    assert kinds["PyMuPDF"] == "library"
    assert kinds["parse_document()"] == "function"
    assert kinds["INC-2041"] == "named_entity"
    assert document["title"] in kinds
    assert kinds[document["title"]] == "document"

    cortex = _node(body, "Cortex AI")
    fastapi = _node(body, "FastAPI")
    edge = _edge_between(body, cortex["id"], fastapi["id"])
    assert edge is not None
    assert edge["relation"] == "uses_technology"
    assert edge["origin"] == "confirmed"
    assert edge["confidence"] >= 0.9
    assert edge["evidence_count"] >= 1

    detail = (await client.get(f"/api/v1/graph/entities/{fastapi['id']}", headers=auth)).json()
    relationship = next(
        item for item in detail["relationships"] if item["other"]["name"] == "Cortex AI"
    )
    assert relationship["relation"] == "uses_technology"
    assert relationship["evidence"], "every confirmed edge carries its quote"
    evidence = relationship["evidence"][0]
    assert "built with" in evidence["quote"].lower()
    assert evidence["document_id"] == document["id"]
    assert evidence["document_title"] == document["title"]
    assert evidence["location"]
    assert evidence["origin"] == "confirmed"

    document_node = _node(body, document["title"])
    discusses = _edge_between(body, document_node["id"], fastapi["id"])
    assert discusses is not None and discusses["relation"] == "discusses"


async def test_every_indexed_edge_is_source_grounded(client, auth):
    await _upload(client, auth)
    body = await _graph(client, auth, limit=400)
    assert body["edges"]
    for edge in body["edges"]:
        assert edge["confidence"] > 0
        assert edge["evidence_count"] >= 1 or edge["origin"] == "confirmed"

    manual = await client.post(
        "/api/v1/graph/topics",
        headers=auth,
        json={"name": "Release readiness"},
    )
    assert manual.status_code == 201, manual.text
    body = await _graph(client, auth, limit=400)
    assert _node(body, "Release readiness")["kind"] == "topic"


async def test_search_filters_and_statistics(client, auth):
    await _upload(client, auth)

    filtered = await _graph(client, auth, q="fastapi")
    assert [node["name"] for node in filtered["nodes"]] == ["FastAPI"]
    assert all(
        edge["source"] == filtered["nodes"][0]["id"] or edge["target"] == filtered["nodes"][0]["id"]
        for edge in filtered["edges"]
    )

    languages = await _graph(client, auth, kinds="language")
    assert languages["nodes"] == []

    depends = await _graph(client, auth, relations="depends_on", limit=400)
    assert depends["edges"]
    assert {edge["relation"] for edge in depends["edges"]} == {"depends_on"}

    inferred = await _graph(client, auth, origin="inferred", limit=400)
    assert inferred["edges"]
    assert {edge["origin"] for edge in inferred["edges"]} == {"inferred"}

    no_docs = await _graph(client, auth, include_documents=False, limit=400)
    assert all(node["kind"] != "document" for node in no_docs["nodes"])
    assert no_docs["stats"]["by_kind"].get("document") is None

    found = await client.get("/api/v1/graph/search", headers=auth, params={"q": "postgres"})
    assert found.status_code == 200
    assert [node["name"] for node in found.json()["nodes"]] == ["PostgreSQL"]

    stats = (await client.get("/api/v1/graph/stats", headers=auth)).json()
    assert stats["node_count"] > 0
    assert stats["edge_count"] > 0
    assert stats["confirmed_edges"] > 0
    assert stats["by_kind"]["document"] == 1
    assert stats["top_entities"][0]["mention_count"] >= 1
    assert stats["average_degree"] > 0


async def test_node_expansion_and_edge_details(client, auth):
    await _upload(client, auth)
    body = await _graph(client, auth)
    fastapi = _node(body, "FastAPI")

    expanded = await client.get(f"/api/v1/graph/entities/{fastapi['id']}/expand", headers=auth)
    assert expanded.status_code == 200
    payload = expanded.json()
    assert payload["nodes"]
    assert all(
        edge["source"] == fastapi["id"] or edge["target"] == fastapi["id"]
        for edge in payload["edges"]
    )
    assert {"Cortex AI", "Pydantic"} <= {node["name"] for node in payload["nodes"]}


async def test_duplicate_nodes_merge_and_keep_aliases(client, auth):
    await _upload(client, auth)
    body = await _graph(client, auth)
    postgres = _node(body, "PostgreSQL")
    before = postgres["mention_count"]

    created = await client.post(
        "/api/v1/graph/topics",
        headers=auth,
        json={"name": "Postgres DB", "related_entity_id": postgres["id"]},
    )
    assert created.status_code == 201, created.text
    topic = created.json()
    assert topic["kind"] == "topic"

    merged = await client.post(
        f"/api/v1/graph/entities/{topic['id']}/merge",
        headers=auth,
        json={"into_id": postgres["id"]},
    )
    assert merged.status_code == 200, merged.text
    assert merged.json()["merged_into"]["name"] == "PostgreSQL"

    body = await _graph(client, auth, limit=400)
    assert _node(body, "Postgres DB") is None
    target = _node(body, "PostgreSQL")
    assert "Postgres DB" in target["aliases"]
    assert target["mention_count"] >= before

    names = [(node["name"], node["kind"]) for node in body["nodes"]]
    assert len(names) == len(set(names)), "no duplicate nodes survive the merge"


async def test_conflicting_names_across_kinds_and_topics(client, auth):
    await _upload(client, auth)
    body = await _graph(client, auth)
    concept = _node(body, "Retrieval")
    topic = (
        await client.post(
            "/api/v1/graph/topics",
            headers=auth,
            json={"name": "Retrieval", "related_entity_id": concept["id"]},
        )
    ).json()
    assert topic["id"] != concept["id"]

    body = await _graph(client, auth, limit=400)
    retrieval_nodes = [node for node in body["nodes"] if node["name"] == "Retrieval"]
    assert {node["kind"] for node in retrieval_nodes} == {"research_concept", "topic"}

    # Approving the same concept twice reuses the topic instead of duplicating it.
    second = (
        await client.post(f"/api/v1/graph/entities/{concept['id']}/approve-topic", headers=auth)
    ).json()
    assert second["id"] == topic["id"]
    body = await _graph(client, auth, limit=400)
    assert len([n for n in body["nodes"] if n["name"] == "Retrieval"]) == 2

    conflict = await client.patch(
        f"/api/v1/graph/entities/{topic['id']}",
        headers=auth,
        json={"name": "Retrieval", "kind": "research_concept"},
    )
    assert conflict.status_code == 409


async def test_relationship_deletion_is_audited_and_survives_reindex(client, auth):
    document = await _upload(client, auth)
    body = await _graph(client, auth)
    cortex = _node(body, "Cortex AI")
    fastapi = _node(body, "FastAPI")
    edge = _edge_between(body, cortex["id"], fastapi["id"])

    deleted = await client.delete(
        f"/api/v1/graph/edges/{edge['id']}", headers=auth, params={"reason": "wrong claim"}
    )
    assert deleted.status_code == 204

    body = await _graph(client, auth, limit=400)
    assert _edge_between(body, cortex["id"], fastapi["id"]) is None

    reindexed = await client.post(f"/api/v1/documents/{document['id']}/reindex", headers=auth)
    assert reindexed.status_code == 200, reindexed.text
    body = await _graph(client, auth, limit=400)
    assert _edge_between(body, cortex["id"], fastapi["id"]) is None, (
        "a human deletion must survive re-ingestion"
    )

    log = (await client.get("/api/v1/graph/corrections", headers=auth)).json()
    actions = [item["action"] for item in log["items"]]
    assert "edge.deleted" in actions
    assert any(item["detail"].get("reason") == "wrong claim" for item in log["items"])


async def test_restricted_content_never_reaches_graph(client, auth):
    member_id, member_auth = await _member(client, auth)
    await _upload(client, auth)
    private = await _upload(client, auth, name="comp.md", content=PRIVATE_DOC)
    space = await client.post(
        "/api/v1/spaces", headers=auth, json={"name": "Compensation", "is_private": True}
    )
    assert space.status_code == 201, space.text
    space_id = space.json()["id"]
    moved = await client.post(f"/api/v1/spaces/{space_id}/documents/{private['id']}", headers=auth)
    assert moved.status_code == 204

    hidden = await client.get("/api/v1/graph/search", headers=member_auth, params={"q": "secret"})
    assert hidden.json()["nodes"] == []
    overview = await _graph(client, member_auth, limit=400)
    assert _node(overview, "SecretVault") is None
    assert _node(overview, "SEC-42") is None
    assert _node(overview, private["title"]) is None

    fastapi = _node(overview, "FastAPI")
    detail = (
        await client.get(f"/api/v1/graph/entities/{fastapi['id']}", headers=member_auth)
    ).json()
    assert all("SecretVault" != item["other"]["name"] for item in detail["relationships"])
    quotes = " ".join(
        evidence["quote"] for item in detail["relationships"] for evidence in item["evidence"]
    )
    assert "salary" not in quotes.lower()

    published = (await client.get(f"/api/v1/graph/entities/{fastapi['id']}", headers=auth)).json()
    assert any(item["other"]["name"] == "SecretVault" for item in published["relationships"])

    grant = await client.post(
        f"/api/v1/spaces/{space_id}/grants",
        headers=auth,
        json={"user_id": str(member_id)},
    )
    assert grant.status_code == 201
    after = await _graph(client, member_auth, limit=400)
    assert _node(after, "SecretVault") is not None
    assert _node(after, "SEC-42") is not None


async def test_large_graph_stays_fast_and_capped(client, auth):
    await _upload(client, auth)
    async with SessionLocal() as session:
        document = (await session.execute(select(Document))).scalars().first()
        chunk = (
            (await session.execute(select(Chunk).where(Chunk.document_id == document.id)))
            .scalars()
            .first()
        )
        entities: list = []
        for index in range(400):
            entity = Entity(
                workspace_id=document.workspace_id,
                name=f"Component {index}",
                normalized_name=f"component {index}",
                kind="technology",
                mention_count=1,
            )
            session.add(entity)
            await session.flush()
            session.add(ChunkEntity(chunk_id=chunk.id, entity_id=entity.id))
            entities.append(entity.id)

        pairs: list[tuple[int, int]] = []
        for source in range(400):
            for offset in (53, 111, 197):
                target = (source + offset) % 400
                if target != source:
                    pairs.append((source, target))
        for index, (source, target) in enumerate(pairs[:1200]):
            edge = Edge(
                workspace_id=document.workspace_id,
                src_entity_id=entities[source],
                dst_entity_id=entities[target],
                relation="related_to",
                weight=1.0,
                origin="inferred",
                confidence=0.4,
                evidence_count=1,
                evidence_chunk_id=chunk.id,
            )
            session.add(edge)
            await session.flush()
            session.add(
                EdgeEvidence(
                    edge_id=edge.id,
                    chunk_id=chunk.id,
                    quote="Component usage",
                    char_start=index,
                    char_end=index + 1,
                    origin="inferred",
                    confidence=0.4,
                )
            )
        await session.commit()

    started = time.perf_counter()
    body = await _graph(client, auth, limit=150)
    elapsed = time.perf_counter() - started
    assert len(body["nodes"]) == 150
    assert elapsed < 3.0, f"overview took {elapsed:.2f}s"
    ids = {node["id"] for node in body["nodes"]}
    assert all(edge["source"] in ids and edge["target"] in ids for edge in body["edges"])

    started = time.perf_counter()
    search = await client.get("/api/v1/graph/search", headers=auth, params={"q": "Component 399"})
    assert time.perf_counter() - started < 2.0
    assert search.json()["nodes"][0]["name"] == "Component 399"

    stats = (await client.get("/api/v1/graph/stats", headers=auth)).json()
    assert stats["node_count"] >= 400
    assert stats["edge_count"] >= 1200


async def test_edge_corrections_validate_input(client, auth):
    await _upload(client, auth)
    body = await _graph(client, auth)
    edge = next(edge for edge in body["edges"] if edge["origin"] == "confirmed")

    patched = await client.patch(
        f"/api/v1/graph/edges/{edge['id']}",
        headers=auth,
        json={"confidence": 0.99, "origin": "confirmed"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["confidence"] == 0.99

    invalid = await client.patch(
        f"/api/v1/graph/edges/{edge['id']}", headers=auth, json={"relation": "invented"}
    )
    assert invalid.status_code == 400

    missing = await client.delete(
        "/api/v1/graph/edges/00000000-0000-0000-0000-000000000000", headers=auth
    )
    assert missing.status_code == 404


async def test_document_delete_removes_its_graph_node(client, auth):
    document = await _upload(client, auth)
    body = await _graph(client, auth)
    assert _node(body, document["title"]) is not None

    deleted = await client.delete(f"/api/v1/documents/{document['id']}", headers=auth)
    assert deleted.status_code == 204
    body = await _graph(client, auth, limit=400)
    assert _node(body, document["title"]) is None
