"""Retry with capped exponential backoff and full jitter (M5-REQ-03a, 03b).

This module decides *when* to try again, never *whether* a failure is safe to
repeat. That judgement belongs to the caller, which knows whether its call
changes anything (ADR-0011): it raises ``TransientFailure`` only for failures
it has already decided are safe to repeat, and anything else it raises passes
straight through on the first attempt.

``sleep`` and ``rand`` are parameters so tests run instantly and
deterministically; production code leaves the defaults.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

T = TypeVar("T")

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetryPolicy:
    """How hard to try. The defaults suit a person-facing workflow: at most
    3.5 seconds of computed backoff (0.5 + 1 + 2), or up to 30 seconds per
    wait when the server asks with ``Retry-After``; then report the failure
    and let the next poll or a person try again."""

    attempts: int = 4
    base_delay: float = 0.5
    max_delay: float = 8.0
    # A server asking us to wait longer than this is down for longer than a
    # caller should block; give up now and say when to come back.
    max_retry_after: float = 30.0

    def __post_init__(self) -> None:
        if self.attempts < 1:
            raise ValueError("attempts must be at least 1")
        if min(self.base_delay, self.max_delay, self.max_retry_after) < 0:
            raise ValueError("delays cannot be negative")

    def backoff(self, retry_number: int, rand: Callable[[], float]) -> float:
        """Full jitter: a random delay up to the capped exponential bound, so
        many clients failing together do not retry together."""
        bound = min(self.max_delay, self.base_delay * 2 ** (retry_number - 1))
        return rand() * bound


class TransientFailure(Exception):
    """Raised inside a retried call to ask for another attempt.

    ``retry_after`` is the server's own wait hint in seconds, when it gave
    one; it replaces the computed backoff.
    """

    def __init__(self, reason: str, *, retry_after: float | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


class RetriesExhausted(Exception):
    """Every allowed attempt failed transiently, or the server asked for a
    wait longer than the policy allows (``gave_up_early``)."""

    def __init__(
        self, attempts: int, last: TransientFailure, *, gave_up_early: bool = False
    ) -> None:
        why = "server asked to wait too long" if gave_up_early else "no attempts left"
        super().__init__(f"{why} after {attempts} attempt(s): {last.reason}")
        self.attempts = attempts
        self.last = last
        self.gave_up_early = gave_up_early

    @property
    def retry_after(self) -> float | None:
        return self.last.retry_after


def retry_call(
    fn: Callable[[int], T],
    policy: RetryPolicy | None = None,
    *,
    sleep: Callable[[float], None] = time.sleep,
    rand: Callable[[], float] = random.random,
) -> T:
    """Call ``fn(attempt)`` until it returns, raises something other than
    ``TransientFailure``, or the policy runs out.

    ``fn`` receives the 1-based attempt number so it can log it.
    """
    policy = policy or RetryPolicy()
    for attempt in range(1, policy.attempts + 1):
        try:
            return fn(attempt)
        except TransientFailure as failure:
            if attempt == policy.attempts:
                raise RetriesExhausted(attempt, failure) from failure
            if failure.retry_after is not None:
                if failure.retry_after > policy.max_retry_after:
                    raise RetriesExhausted(attempt, failure, gave_up_early=True) from failure
                delay = max(0.0, failure.retry_after)
            else:
                delay = policy.backoff(attempt, rand)
            log.warning(
                "retrying",
                extra={"attempt": attempt, "delay_s": round(delay, 3), "reason": failure.reason},
            )
            sleep(delay)
    raise AssertionError("unreachable: the loop returns or raises")  # pragma: no cover
