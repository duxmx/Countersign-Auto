"""Scripted failures for the emulators."""

from __future__ import annotations

from dataclasses import dataclass

import httpx2


@dataclass
class Failure:
    """One scripted failure.

    ``what`` is a status code to answer with, a transport exception class
    to raise, or None to let one matching request through untouched, so a
    failure can be aimed past the first few calls. ``after_acting`` makes the emulator do the work first and fail
    afterwards, as a gateway timeout does when the backend already committed:
    the case ADR-0011 is about.
    """

    what: int | type[httpx2.TransportError] | None
    method: str | None = None
    after_acting: bool = False
    retry_after: str | None = None

    def matches(self, request: httpx2.Request) -> bool:
        return self.method is None or request.method == self.method

    def fire(self, request: httpx2.Request) -> httpx2.Response:
        if isinstance(self.what, int):
            headers = {"Retry-After": self.retry_after} if self.retry_after else {}
            return httpx2.Response(self.what, json={}, headers=headers)
        raise self.what("emulated failure", request=request)


class FailureQueue:
    def __init__(self) -> None:
        self._queue: list[Failure] = []

    def add(
        self,
        what: int | type[httpx2.TransportError] | None,
        *,
        times: int = 1,
        method: str | None = None,
        after_acting: bool = False,
        retry_after: str | None = None,
    ) -> None:
        self._queue += [Failure(what, method, after_acting, retry_after) for _ in range(times)]

    def take(self, request: httpx2.Request) -> Failure | None:
        for i, failure in enumerate(self._queue):
            if failure.matches(request):
                return self._queue.pop(i)
        return None

    def run(self, request: httpx2.Request, act) -> httpx2.Response:
        """Answer ``request`` with ``act``, unless a failure is scripted."""
        failure = self.take(request)
        if failure is None or failure.what is None:
            return act(request)
        if failure.after_acting:
            act(request)
        return failure.fire(request)
