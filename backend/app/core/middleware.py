"""Request correlation, latency metrics, access logs and security headers."""

import logging
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import get_settings
from app.core.logging_config import request_id_var, span_id_var, trace_id_var
from app.core.metrics import observe_request

logger = logging.getLogger("cortex.access")

_SECURITY_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"geolocation=(), microphone=(), camera=()"),
)

_QUIET_PATHS = {"/api/v1/healthz", "/api/v1/readyz", "/api/v1/metrics"}


def _correlation_id(scope: Scope, header: bytes) -> str:
    for key, value in scope.get("headers", []):
        if key.lower() == header:
            return value.decode("latin-1")[:128]
    return ""


def _traceparent(scope: Scope) -> tuple[str, str]:
    raw = _correlation_id(scope, b"traceparent")
    parts = raw.split("-")
    if len(parts) == 4 and len(parts[1]) == 32 and len(parts[2]) == 16:
        return parts[1], parts[2]
    return uuid.uuid4().hex, uuid.uuid4().hex[:16]


class ObservabilityMiddleware:
    """Pure ASGI middleware so it does not buffer responses or break streaming."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        settings = get_settings()
        request_id = _correlation_id(scope, b"x-request-id") or uuid.uuid4().hex
        trace_id, span_id = _traceparent(scope)
        tokens = (
            request_id_var.set(request_id),
            trace_id_var.set(trace_id),
            span_id_var.set(span_id),
        )
        started = time.perf_counter()
        status_code = "500"

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = str(message["status"])
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode()))
                headers.extend(_SECURITY_HEADERS)
                if settings.hsts_enabled:
                    headers.append(
                        (
                            b"strict-transport-security",
                            b"max-age=31536000; includeSubDomains",
                        )
                    )
                if not any(key.lower() == b"traceparent" for key, _ in headers):
                    headers.append((b"traceparent", f"00-{trace_id}-{span_id}-01".encode()))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - started
            path = scope.get("path", "")
            route = scope.get("route")
            path_label = getattr(route, "path", None) or path
            method = scope.get("method", "")
            observe_request(method, path_label, int(status_code), elapsed)
            if path not in _QUIET_PATHS:
                logger.info(
                    "request completed",
                    extra={
                        "method": method,
                        "path": path_label,
                        "status": int(status_code),
                        "duration_ms": round(elapsed * 1000, 2),
                        "client": (scope.get("client") or ("", 0))[0],
                    },
                )
            for var, token in zip((request_id_var, trace_id_var, span_id_var), tokens, strict=True):
                var.reset(token)
