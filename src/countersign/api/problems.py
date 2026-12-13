"""Error responses as RFC 9457 problem details, and the request body limit.

A client of the API is a program, so every refusal has one machine-readable
shape (M9-REQ-06a): ``type``, ``title``, ``status`` and ``detail``. The
``type`` is ``about:blank`` throughout, which RFC 9457 defines as "the
status code says it all"; the ``detail`` says what to fix.
"""

from __future__ import annotations

from collections.abc import Mapping
from http import HTTPStatus
from typing import Any

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

PROBLEM_TYPE = "application/problem+json"

# Larger than any email worth storing as a request, and small enough that a
# client cannot make the server hold an unbounded body in memory.
MAX_BODY_BYTES = 256 * 1024


def problem(
    status: int,
    detail: str,
    *,
    headers: Mapping[str, str] | None = None,
    **extra: Any,
) -> JSONResponse:
    return JSONResponse(
        {
            "type": "about:blank",
            "title": HTTPStatus(status).phrase,
            "status": status,
            "detail": detail,
            **extra,
        },
        status_code=status,
        headers=dict(headers or {}),
        media_type=PROBLEM_TYPE,
    )


TOO_LARGE = f"The request body is larger than {MAX_BODY_BYTES // 1024} KiB."


class BodyLimit:
    """Refuse a request body over ``limit`` bytes with 413 (M9-REQ-06d).

    A declared ``Content-Length`` over the limit is refused before anything
    is read. A body that does not declare its length, or declares less than
    it sends, is counted as it arrives, and the read fails once it passes
    the limit; the failure is an HTTPException, so the API's own handler
    turns it into a problem response.
    """

    def __init__(self, app: ASGIApp, limit: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = Headers(scope=scope).get("content-length")
        if declared is not None:
            if not declared.isdigit():
                await problem(400, "The Content-Length header is not a number.")(
                    scope, receive, send
                )
                return
            if int(declared) > self.limit:
                await problem(413, TOO_LARGE)(scope, receive, send)
                return

        received = 0

        async def counted() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.limit:
                    raise HTTPException(413, TOO_LARGE)
            return message

        await self.app(scope, counted, send)
