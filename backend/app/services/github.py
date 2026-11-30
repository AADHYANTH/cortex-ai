"""GitHub integration client: PAT and GitHub App auth, repo discovery, indexing hooks.

The client is deliberately mockable: pass any object with the same ``get`` /
``post`` coroutine methods (an httpx.AsyncClient, or a stub in tests).
"""

from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

GITHUB_API = "https://api.github.com"
MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = 0.4
TIMEOUT_SECONDS = 30.0


class GithubError(Exception):
    """A GitHub API failure with a stable category for request logs."""

    def __init__(self, message: str, status: int = 0, category: str = "github_error") -> None:
        super().__init__(message)
        self.status = status
        self.category = category


class GithubAuthError(GithubError):
    def __init__(self, message: str = "GitHub credential rejected") -> None:
        super().__init__(message, status=401, category="github_auth")


@dataclass
class GithubRepoInfo:
    full_name: str
    clone_url: str
    default_branch: str
    language: str = ""
    description: str = ""
    private: bool = False


@dataclass
class GithubBranch:
    name: str
    commit: str = ""


@dataclass
class GithubUser:
    login: str
    scopes: list[str] = field(default_factory=list)


def _error_for_response(response: httpx.Response) -> GithubError:
    """Map a failed GitHub response to the stable error category clients depend on."""
    code = response.status_code
    if code == 401:
        return GithubAuthError()
    if code == 403 and response.headers.get("x-ratelimit-remaining") == "0":
        return GithubError(
            "GitHub rate limit exhausted", status=403, category="github_rate_limited"
        )
    if code >= 500:
        return GithubError(
            f"github server error: {code}", status=code, category="github_server_error"
        )
    if code == 404:
        return GithubError("not found", status=404, category="github_not_found")
    return GithubError(
        f"github rejected request: {code}", status=code, category="github_bad_request"
    )


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


class GithubClient:
    """REST client with retries, timeouts and stable error categories."""

    def __init__(self, token: str, http: Any | None = None) -> None:
        self.token = token
        self._http = http
        self.rate_limit_remaining: int | None = None

    def _transport(self) -> Any:
        if self._http is not None:
            return self._http
        return httpx.AsyncClient(
            base_url=GITHUB_API,
            headers=_headers(self.token),
            timeout=TIMEOUT_SECONDS,
        )

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        async with self._transport() as http:
            last_error: GithubError | None = None
            for attempt in range(MAX_RETRIES):
                try:
                    response = await http.request(method, path, **kwargs)
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_error = GithubError(
                        f"github unreachable: {exc}", category="github_unreachable"
                    )
                else:
                    self.rate_limit_remaining = response.headers.get("x-ratelimit-remaining")
                    if response.status_code < 400:
                        return response
                    error = _error_for_response(response)
                    if error.status < 500:
                        raise error
                    last_error = error
                if attempt < MAX_RETRIES - 1:
                    await asyncio.sleep(RETRY_BACKOFF_SECONDS * (2**attempt))
            raise last_error or GithubError("github request failed", category="github_error")

    async def validate(self) -> GithubUser:
        response = await self._request("GET", "/user")
        data = response.json()
        return GithubUser(
            login=data.get("login", ""), scopes=[scope["name"] for scope in data.get("scopes", [])]
        )

    async def list_repos(self) -> list[GithubRepoInfo]:
        repos: list[GithubRepoInfo] = []
        page = 1
        while True:
            response = await self._request(
                "GET", "/user/repos", params={"per_page": 100, "page": page}
            )
            batch = response.json()
            repos.extend(
                GithubRepoInfo(
                    full_name=item["full_name"],
                    clone_url=item.get("clone_url", ""),
                    default_branch=item.get("default_branch", "main"),
                    language=item.get("language") or "",
                    description=item.get("description") or "",
                    private=bool(item.get("private")),
                )
                for item in batch
            )
            if len(batch) < 100:
                return repos
            page += 1

    async def get_repo(self, full_name: str) -> GithubRepoInfo:
        response = await self._request("GET", f"/repos/{full_name}")
        item = response.json()
        return GithubRepoInfo(
            full_name=item["full_name"],
            clone_url=item.get("clone_url", ""),
            default_branch=item.get("default_branch", "main"),
            language=item.get("language") or "",
            description=item.get("description") or "",
            private=bool(item.get("private")),
        )

    async def list_branches(self, full_name: str) -> list[GithubBranch]:
        response = await self._request(
            "GET", f"/repos/{full_name}/branches", params={"per_page": 100}
        )
        return [
            GithubBranch(name=b["name"], commit=b.get("commit", {}).get("sha", ""))
            for b in response.json()
        ]


def authenticated_clone_url(clone_url: str, token: str) -> str:
    """Embed the token in an https clone URL; only https URLs are allowed."""
    if not clone_url.startswith(("https://", "http://")):
        raise GithubError("only https clone URLs are supported", category="github_bad_request")
    scheme, _, rest = clone_url.partition("://")
    return f"{scheme}://x-access-token:{token}@{rest}"


def new_pat_token() -> str:
    return secrets.token_urlsafe(32)


def app_jwt(app_id: str, private_key: str) -> str:
    import jwt

    now = int(time.time())
    return jwt.encode(
        {"iat": now - 60, "exp": now + 540, "iss": app_id}, private_key, algorithm="RS256"
    )


async def installation_token(
    app_id: str, installation_id: str, private_key: str, http: Any | None = None
) -> str:
    client = GithubClient(app_jwt(app_id, private_key), http=http)
    response = await client._request("POST", f"/app/installations/{installation_id}/access_tokens")  # noqa: SLF001 - single use
    return response.json().get("token", "")
