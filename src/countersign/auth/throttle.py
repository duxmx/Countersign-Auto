"""Throttling wrong guesses at a key (M15, ADR-0023).

Failures are counted per key prefix, not per client address. The
dashboard and the API listen on loopback only, so every caller has the
same address and a budget per address would let one broken script lock
everyone out. A prefix names the one secret being guessed at.

A key's 256-bit secret is what makes guessing impractical (ADR-0010).
This bounds how fast guesses can be made and how much noise they make;
it is not what keeps a key safe.
"""

from __future__ import annotations

import logging
import math
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime

from countersign.auth.keys import parse_prefix
from countersign.auth.principals import AuthenticationError, authenticate_key
from countersign.db.models import Principal

log = logging.getLogger(__name__)

LIMIT = 10
WINDOW_SECONDS = 60.0
MAX_TRACKED = 10_000


class Throttled(Exception):
    """Too many wrong guesses at this prefix; the key was not looked at.

    Deliberately not an ``AuthenticationError``: a caller has to choose to
    answer 429, and one that forgot fails loudly instead of answering 401.
    """

    def __init__(self, retry_after: int) -> None:
        super().__init__("too many wrong keys; try again later")
        self.retry_after = retry_after


class GuessLimit:
    """How many wrong guesses each key prefix has had lately.

    Held in memory, in the one process that serves the dashboard and the
    API, and used from its worker threads, so every method takes the lock.
    The clock is monotonic: setting the machine's clock back must neither
    extend a throttle nor cancel one.
    """

    def __init__(
        self,
        *,
        limit: int = LIMIT,
        window: float = WINDOW_SECONDS,
        max_tracked: int = MAX_TRACKED,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = limit
        self._window = window
        self._max_tracked = max_tracked
        self._clock = clock
        self._lock = threading.Lock()
        # Insertion-ordered, so the first key is the prefix tracked longest.
        self._failures: dict[str, deque[float]] = {}

    def retry_after(self, prefix: str) -> int | None:
        """Whole seconds until ``prefix`` may be tried again, or None if it
        may be tried now."""
        with self._lock:
            times = self._recent(prefix)
            if times is None or len(times) < self._limit:
                return None
            return max(1, math.ceil(times[0] + self._window - self._clock()))

    def failed(self, prefix: str) -> None:
        """Count one wrong guess at ``prefix``."""
        with self._lock:
            times = self._recent(prefix)
            if times is None:
                if len(self._failures) >= self._max_tracked:
                    # A caller cycling through invented prefixes cannot grow
                    # the table: the one tracked longest makes room.
                    del self._failures[next(iter(self._failures))]
                times = self._failures[prefix] = deque(maxlen=self._limit)
            times.append(self._clock())

    def tracked(self) -> int:
        with self._lock:
            return len(self._failures)

    def _recent(self, prefix: str) -> deque[float] | None:
        """The prefix's failures still inside the window; forgets the prefix
        once none are. Called with the lock held."""
        times = self._failures.get(prefix)
        if times is None:
            return None
        oldest = self._clock() - self._window
        while times and times[0] <= oldest:
            times.popleft()
        if not times:
            del self._failures[prefix]
            return None
        return times


def authenticate_throttled(
    limit: GuessLimit,
    conn: sqlite3.Connection,
    raw_key: object,
    *,
    now: datetime | None = None,
) -> tuple[Principal, int]:
    """``authenticate_key``, unless this key's prefix has had too many wrong
    guesses lately, in which case ``Throttled`` and the key is not checked.

    Every failure of a well-formed key counts, whatever its cause and
    whether or not the prefix exists, so being throttled says nothing about
    a key that being refused did not (ADR-0010). A malformed key is not
    counted: it has no prefix and can never be right. The right key is
    refused too while its prefix is throttled; a throttle that still
    checked every guess would limit nothing.
    """
    prefix = parse_prefix(raw_key) if isinstance(raw_key, str) else None
    if prefix is None:
        return authenticate_key(conn, raw_key, now=now)
    wait = limit.retry_after(prefix)
    if wait is not None:
        log.warning("authentication throttled", extra={"key_prefix": prefix, "retry_after": wait})
        raise Throttled(wait)
    try:
        return authenticate_key(conn, raw_key, now=now)
    except AuthenticationError:
        limit.failed(prefix)
        raise
