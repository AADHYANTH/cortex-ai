import json

DOC = """# Retrieval design

Reciprocal rank fusion combines the vector ranking and the keyword ranking with
the constant k equal to 60. The candidate pool holds 40 chunks.
"""

UNRELATED = """# Facilities

The office coffee machine is cleaned every Friday by the facilities team.
"""

REFUSAL = "The indexed documents do not contain enough information to answer this question."


async def _upload(client, auth, content=DOC, name="design.md"):
    return await client.post(
        "/api/v1/documents",
        headers=auth,
        files={"file": (name, content.encode(), "text/markdown")},
    )


async def test_answer_cites_the_retrieved_chunk(client, auth):
    document = (await _upload(client, auth)).json()
    response = await client.post(
        "/api/v1/chat",
        headers=auth,
        json={"question": "What constant does reciprocal rank fusion use?"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] in {"extractive", "llm"}
    assert body["citations"], "an answer about indexed content must cite it"
    citation = body["citations"][0]
    assert citation["document_id"] == document["id"]
    assert citation["document_title"]
    # Markdown has no page numbers; the assistant must not invent one.
    assert citation["page"] is None
    assert body["trace_id"]
    assert body["audit"]["invalid_markers"] == []
    assert "[1]" in body["answer"]


async def test_unanswerable_question_refuses_instead_of_guessing(client, auth):
    await _upload(client, auth, content=UNRELATED, name="facilities.md")
    response = await client.post(
        "/api/v1/chat",
        headers=auth,
        json={"question": "What is the refund policy for annual plans?"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["insufficient_evidence"] is True
    assert body["mode"] == "insufficient"
    assert body["answer"].strip() == REFUSAL


async def test_answer_never_cites_another_workspaces_document(client, auth):
    await _upload(client, auth)
    other = await client.post(
        "/api/v1/auth/register",
        json={"email": "other@example.com", "password": "correct-horse-9", "display_name": "O"},
    )
    other_auth = {"Authorization": f"Bearer {other.json()['access_token']}"}
    response = await client.post(
        "/api/v1/chat",
        headers=other_auth,
        json={"question": "What constant does reciprocal rank fusion use?"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["insufficient_evidence"] is True
    assert body["citations"] == []


async def test_conversation_history_is_used_for_followups(client, auth):
    await _upload(client, auth)
    first = await client.post(
        "/api/v1/chat",
        headers=auth,
        json={"question": "What constant does reciprocal rank fusion use?"},
    )
    conversation_id = first.json()["conversation_id"]
    followup = await client.post(
        "/api/v1/chat",
        headers=auth,
        json={
            "question": "What about the candidate pool size?",
            "conversation_id": conversation_id,
        },
    )
    assert followup.status_code == 200, followup.text
    body = followup.json()
    assert body["conversation_id"] == conversation_id
    assert body["plan"]["followup"] is True
    history = await client.get(f"/api/v1/conversations/{conversation_id}/messages", headers=auth)
    messages = history.json()
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    assert messages[1]["citations"]


async def test_streaming_emits_plan_sources_tokens_and_done(client, auth):
    await _upload(client, auth)
    events: list[str] = []
    done_payload: dict = {}
    async with client.stream(
        "POST",
        "/api/v1/chat/stream",
        headers=auth,
        json={"question": "What constant does reciprocal rank fusion use?"},
    ) as response:
        assert response.status_code == 200
        async for line in response.aiter_lines():
            if line.startswith("event: "):
                events.append(line[7:].strip())
            elif line.startswith("data: ") and events and events[-1] == "done":
                done_payload = json.loads(line[6:])
    assert events[0] == "plan"
    assert "sources" in events
    assert "token" in events
    assert events[-1] == "done"
    assert done_payload["citations"]
    assert done_payload["audit"]["invalid_markers"] == []
    assert done_payload["conversation_id"]
    assert done_payload["usage"]["completion_tokens"] >= 1
