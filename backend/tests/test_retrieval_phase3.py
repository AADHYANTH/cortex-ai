from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models import User

PUBLIC_DOC = """# Retrieval design

Reciprocal rank fusion combines the vector ranking and the keyword ranking with
the constant k equal to 60. Candidate pools hold 40 chunks and the default
result count is 8.
"""

PRIVATE_DOC = """# Compensation

The staff engineer base salary is 245000 USD per year. On-call compensation is
500 USD per shift.
"""

INCIDENT_DOC = """# Incidents

INC-2041 was caused by missing cache jitter, which produced a stampede.
"""


async def _upload(client, auth, name="design.md", content=PUBLIC_DOC, **form):
    return await client.post(
        "/api/v1/documents",
        headers=auth,
        files={"file": (name, content.encode(), "text/markdown")},
        data=form or None,
    )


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
        "/api/v1/workspace/members",
        headers=owner_auth,
        json={"user_id": str(user_id)},
    )
    assert added.status_code == 201, added.text
    login = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "member-pass-9"}
    )
    assert login.status_code == 200, login.text
    return user_id, {"Authorization": f"Bearer {login.json()['access_token']}"}


async def test_hybrid_modes_return_highlights_and_plan(client, auth):
    document = (await _upload(client, auth)).json()
    assert document["status"] == "ready"

    for mode in ("keyword", "vector", "hybrid"):
        response = await client.post(
            "/api/v1/search",
            headers=auth,
            json={"query": "reciprocal rank fusion constant 60", "mode": mode, "limit": 5},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["results"], mode
        assert body["results"][0]["document_id"] == document["id"]
        assert body["results"][0]["location"]
        assert body["timings"]
        assert body["plan"]["intent"]

    hybrid = (
        await client.post(
            "/api/v1/search",
            headers=auth,
            json={
                "query": "how does rrf fuse vector and keyword ranks",
                "rerank": "lexical",
                "fusion": "weighted",
            },
        )
    ).json()
    assert hybrid["fusion"] == "weighted"
    assert hybrid["results"][0]["rerank_score"] is not None
    snippets = " ".join(hit["snippet"] for hit in hybrid["results"])
    assert "<mark>" in snippets
    assert any(hit["matched_by"] for hit in hybrid["results"])


async def test_expansion_and_filters(client, auth):
    first = (await _upload(client, auth, name="a.md")).json()
    second = (
        await _upload(
            client,
            auth,
            name="b.md",
            content="# Security\n\nAccess tokens expire after 720 minutes.\n",
        )
    ).json()

    response = await client.post(
        "/api/v1/search",
        headers=auth,
        json={
            "query": "rrf constant",
            "filters": {"document_ids": [second["id"]]},
            "limit": 5,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [hit["document_id"] for hit in body["results"]] == [second["id"]]
    assert "reciprocal rank fusion" in body["plan"]["expansions"]
    assert body["results"][0]["document_id"] != first["id"]


async def test_private_space_is_invisible_until_granted(client, auth):
    member_id, member_auth = await _member(client, auth)
    document = (await _upload(client, auth, content=PRIVATE_DOC)).json()

    space = await client.post(
        "/api/v1/spaces",
        headers=auth,
        json={"name": "Compensation", "is_private": True},
    )
    assert space.status_code == 201, space.text
    space_id = space.json()["id"]
    moved = await client.post(f"/api/v1/spaces/{space_id}/documents/{document['id']}", headers=auth)
    assert moved.status_code == 204

    query = {"query": "staff engineer base salary", "limit": 10}
    before = await client.post("/api/v1/search", headers=member_auth, json=query)
    assert before.status_code == 200, before.text
    assert all(hit["document_id"] != document["id"] for hit in before.json()["results"])
    assert before.json()["results"] == [] or all(
        "salary" not in hit["snippet"].lower() for hit in before.json()["results"]
    )

    granted = await client.post(
        f"/api/v1/spaces/{space_id}/grants",
        headers=auth,
        json={"user_id": str(member_id)},
    )
    assert granted.status_code == 201

    after = await client.post("/api/v1/search", headers=member_auth, json=query)
    assert any(hit["document_id"] == document["id"] for hit in after.json()["results"])


async def test_restricted_source_requires_grant(client, auth):
    _, member_auth = await _member(client, auth)
    source = await client.post(
        "/api/v1/sources",
        headers=auth,
        json={"name": "incident-registry", "kind": "folder", "access_scope": "restricted"},
    )
    assert source.status_code == 201, source.text
    source_id = source.json()["id"]
    document = (
        await _upload(client, auth, name="incidents.md", content=INCIDENT_DOC, source_id=source_id)
    ).json()
    assert document["status"] == "ready"

    query = {"query": "INC-2041 cache jitter root cause", "limit": 10}
    before = await client.post("/api/v1/search", headers=member_auth, json=query)
    assert all(hit["document_id"] != document["id"] for hit in before.json()["results"])

    members = await client.get("/api/v1/workspace/members", headers=auth)
    member_id = next(m["id"] for m in members.json() if m["role"] == "member")
    grant = await client.post(
        f"/api/v1/sources/{source_id}/grants",
        headers=auth,
        json={"user_id": member_id},
    )
    assert grant.status_code == 201
    after = await client.post("/api/v1/search", headers=member_auth, json=query)
    assert any(hit["document_id"] == document["id"] for hit in after.json()["results"])


async def test_model_settings_validate_embedding_dimension(client, auth):
    view = await client.get("/api/v1/settings/models", headers=auth)
    assert view.status_code == 200
    assert view.json()["embedding"]["dim"] == 384
    assert view.json()["embedding"]["provider"] == "local"

    rejected = await client.put(
        "/api/v1/settings/models",
        headers=auth,
        json={"embedding": {"provider": "local", "model": "other", "dim": 768}},
    )
    assert rejected.status_code == 422
    assert "dimension" in rejected.json()["detail"]

    accepted = await client.put(
        "/api/v1/settings/models",
        headers=auth,
        json={"embedding": {"provider": "local", "model": "local-hash-v2", "dim": 384}},
    )
    assert accepted.status_code == 200
    assert accepted.json()["embedding"]["model"] == "local-hash-v2"
