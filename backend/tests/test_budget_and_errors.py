"""Per-user AI budgets and browser error intake."""

import pytest

from app.core.config import get_settings


async def test_chat_rejects_requests_over_the_per_minute_budget(client, auth, monkeypatch):
    monkeypatch.setattr(get_settings(), "rate_limit_ai_per_minute", 2)

    for _ in range(2):
        response = await client.post(
            "/api/v1/chat",
            headers=auth,
            json={"question": "Anything about pricing?"},
        )
        assert response.status_code == 200, response.text

    blocked = await client.post(
        "/api/v1/chat",
        headers=auth,
        json={"question": "Anything about pricing?"},
    )
    assert blocked.status_code == 429, blocked.text
    assert blocked.headers["Retry-After"].isdigit()
    assert "budget" in blocked.json()["detail"].lower()


async def test_daily_budget_blocks_after_limit(client, auth, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "rate_limit_ai_per_minute", 10_000)
    monkeypatch.setattr(settings, "ai_daily_request_limit", 1)

    first = await client.post(
        "/api/v1/chat", headers=auth, json={"question": "Anything about pricing?"}
    )
    assert first.status_code == 200, first.text

    second = await client.post(
        "/api/v1/chat", headers=auth, json={"question": "Anything about pricing?"}
    )
    assert second.status_code == 429, second.text


async def test_client_error_report_is_accepted(client):
    response = await client.post(
        "/api/v1/client-errors",
        json={
            "message": "TypeError: cannot read properties of undefined",
            "stack": "at page.tsx:10",
            "url": "http://localhost:3000/search",
            "user_agent": "pytest",
        },
    )
    assert response.status_code == 204, response.text


@pytest.mark.parametrize("payload", [{}, {"message": ""}, {"message": "x" * 3000}])
async def test_client_error_report_validates_payload(client, payload):
    response = await client.post("/api/v1/client-errors", json=payload)
    assert response.status_code == 422, response.text
