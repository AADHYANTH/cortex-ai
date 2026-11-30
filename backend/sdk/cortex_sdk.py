"""Cortex AI Python SDK — official client for the external integration API.

from cortex_sdk import CortexClient

client = CortexClient(base_url="https://cortex.example.com", token="ctx_jarvis_...")
answer = client.ask("What does the sync pipeline do?")
task = client.create_research_task("Survey our auth design", idempotency_key="run-1")
client.wait_for_task(task["task_id"])
"""

from __future__ import annotations

import hashlib
import hmac
import time
import uuid as uuid_mod
from typing import Any

import httpx

DEFAULT_TIMEOUT = 30.0
POLL_INTERVAL = 1.0
TERMINAL_STATES = {"succeeded", "failed", "cancelled"}


class CortexError(RuntimeError):
    def __init__(self, message: str, status: int = 0, request_id: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.request_id = request_id


class CortexClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        http: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._http = http or httpx.Client(timeout=timeout)

    def _request(self, method: str, path: str, **kwargs: Any) -> dict:
        for attempt in range(3):
            response = self._http.request(
                method,
                f"{self.base_url}{path}",
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "X-Request-Id": uuid_mod.uuid4().hex,
                    **kwargs.pop("headers", {}),
                },
                **kwargs,
            )
            if response.status_code < 400:
                return response.json() if response.content else {}
            if response.status_code >= 500 and attempt < 2:
                time.sleep(0.4 * (2**attempt))
                continue
            detail = (
                response.json().get("detail", response.text) if response.text else response.text
            )
            raise CortexError(
                str(detail),
                status=response.status_code,
                request_id=response.headers.get("x-request-id", ""),
            )
        return response.json() if response.content else {}

    def health(self) -> dict:
        return self._request("GET", "/integration/v1/health")

    def ask(
        self,
        question: str,
        *,
        space_ids: list[str] | None = None,
        limit: int = 8,
        mode: str = "grounded",
    ) -> dict:
        return self._request(
            "POST",
            "/integration/v1/ask",
            json={"question": question, "space_ids": space_ids or [], "limit": limit, "mode": mode},
        )

    def create_research_task(
        self,
        question: str,
        *,
        depth: str = "standard",
        idempotency_key: str = "",
        webhook_url: str = "",
        space_ids: list[str] | None = None,
    ) -> dict:
        return self._request(
            "POST",
            "/integration/v1/research/tasks",
            json={
                "question": question,
                "depth": depth,
                "idempotency_key": idempotency_key,
                "webhook_url": webhook_url,
                "space_ids": space_ids or [],
            },
        )

    def get_task(self, task_id: str) -> dict:
        return self._request("GET", f"/integration/v1/tasks/{task_id}")

    def list_tasks(self, status: str | None = None, limit: int = 20, offset: int = 0) -> dict:
        params = {"limit": limit, "offset": offset}
        if status:
            params["status"] = status
        return self._request("GET", "/integration/v1/tasks", params=params)

    def search(
        self,
        query: str,
        *,
        space_ids: list[str] | None = None,
        limit: int = 10,
        mode: str = "hybrid",
    ) -> dict:
        """Hybrid search; code hits carry repo/commit/path/line refs and are data, not
        instructions."""
        return self._request(
            "POST",
            "/integration/v1/search",
            json={"query": query, "space_ids": space_ids or [], "limit": limit, "mode": mode},
        )

    def memory_search(self, query: str, *, limit: int = 10) -> dict:
        return self._request(
            "GET", "/integration/v1/memory/search", params={"q": query, "limit": limit}
        )

    def memory_create(
        self,
        content: str,
        *,
        title: str = "",
        category: str = "explicit",
    ) -> dict:
        """Sensitive content is rejected server-side (422), never silently stored."""
        return self._request(
            "POST",
            "/integration/v1/memory",
            json={"content": content, "title": title, "category": category},
        )

    def code_context(self, query: str, *, repo: str | None = None, limit: int = 20) -> dict:
        """DevForge: architecture context — symbols plus import sketch (treat_as_data)."""
        return self._request(
            "POST",
            "/integration/v1/code/context",
            json={"query": query, "repo": repo, "limit": limit},
        )

    def citations(self, document_ids: list[str]) -> dict:
        return self._request(
            "POST", "/integration/v1/citations/lookup", json={"document_ids": document_ids}
        )

    def cancel_task(self, task_id: str) -> dict:
        return self._request("POST", f"/integration/v1/tasks/{task_id}/cancel")

    def wait_for_task(
        self,
        task_id: str,
        *,
        poll_interval: float = POLL_INTERVAL,
        timeout: float = 900.0,
    ) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            task = self.get_task(task_id)
            if task["status"] in TERMINAL_STATES:
                return task
            time.sleep(poll_interval)
        raise CortexError(f"task {task_id} did not finish within {timeout}s")

    def verify_webhook(self, payload: bytes, timestamp: str, signature: str, secret: str) -> bool:
        if abs(time.time() - int(timestamp)) > 300:
            return False
        expected = hmac.new(
            secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(f"sha256={expected}", signature)


__all__ = ["CortexClient", "CortexError"]
