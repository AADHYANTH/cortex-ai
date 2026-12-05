"""Browser error intake.

The web app reports uncaught errors and unhandled rejections here. The endpoint
is intentionally unauthenticated (errors can happen before sign-in) and is
rate-limited per IP so it cannot be used to flood the log or Sentry quota.
"""

import logging

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.api.deps import client_ip
from app.core.config import get_settings
from app.core.ratelimit import throttle

router = APIRouter(tags=["observability"])
log = logging.getLogger("cortex.client")

MAX_REPORTS_PER_MINUTE = 30


class ClientErrorIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    stack: str = Field(default="", max_length=8000)
    url: str = Field(default="", max_length=2000)
    user_agent: str = Field(default="", max_length=500)


@router.post("/client-errors", status_code=status.HTTP_204_NO_CONTENT)
async def report_client_error(payload: ClientErrorIn, request: Request) -> Response:
    retry_after = await throttle("client-errors", client_ip(request), MAX_REPORTS_PER_MINUTE, 60)
    if retry_after:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many error reports",
            headers={"Retry-After": str(retry_after)},
        )
    log.error(
        "client error: %s",
        payload.message,
        extra={"url": payload.url, "user_agent": payload.user_agent},
    )
    settings = get_settings()
    if settings.sentry_dsn:
        import sentry_sdk

        with sentry_sdk.new_scope() as scope:
            scope.set_tag("source", "browser")
            scope.set_extra("stack", payload.stack)
            scope.set_extra("url", payload.url)
            scope.set_extra("user_agent", payload.user_agent)
            sentry_sdk.capture_message(payload.message, level="error")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
