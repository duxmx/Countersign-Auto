"""Wire a live connector's HttpService to an emulator, with no real waiting."""

from __future__ import annotations

from collections.abc import Callable

import httpx2

from countersign.connectors.http import HttpService, make_client
from countersign.retry import RetryPolicy


def http_service(
    service: str,
    fake: Callable[[httpx2.Request], httpx2.Response],
    *,
    base_url: str = "",
    auth: tuple[str, str] | None = None,
    attempts: int = 4,
    sleeps: list[float] | None = None,
) -> HttpService:
    client = make_client(base_url=base_url, auth=auth, transport=httpx2.MockTransport(fake))
    record = sleeps if sleeps is not None else []
    return HttpService(
        service, client, RetryPolicy(attempts=attempts), sleep=record.append, rand=lambda: 1.0
    )
