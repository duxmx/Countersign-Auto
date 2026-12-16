"""Throttling wrong guesses at a key (M15, ADR-0023). The clock is a
variable the test moves; nothing here waits."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest

from countersign.auth.principals import (
    AuthenticationError,
    deactivate_principal,
    issue_key,
    revoke_key,
)
from countersign.auth.throttle import (
    LIMIT,
    MAX_TRACKED,
    WINDOW_SECONDS,
    GuessLimit,
    Throttled,
    authenticate_throttled,
)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def limit(clock):
    return GuessLimit(clock=clock)


def wrong(issued) -> str:
    """The right prefix with a wrong secret."""
    return issued.raw_key[:-4] + ("AAAA" if not issued.raw_key.endswith("AAAA") else "BBBB")


def guess(limit, db, key, times=1):
    for _ in range(times):
        with pytest.raises(AuthenticationError):
            authenticate_throttled(limit, db, key)


def test_the_budget_is_ten_a_minute():
    """Covers: M15-REQ-02a"""
    assert (LIMIT, WINDOW_SECONDS, MAX_TRACKED) == (10, 60.0, 10_000)


def test_the_eleventh_wrong_guess_is_refused_without_looking(db, principals, limit, monkeypatch):
    """Covers: M15-REQ-01a, M15-REQ-02a"""
    reviewer = principals["reviewer"]
    guess(limit, db, wrong(reviewer), times=10)

    def must_not_run(*args, **kwargs):
        raise AssertionError("a throttled key must not be checked")

    monkeypatch.setattr("countersign.auth.throttle.authenticate_key", must_not_run)
    with pytest.raises(Throttled) as refused:
        authenticate_throttled(limit, db, wrong(reviewer))
    assert refused.value.retry_after == 60
    assert not isinstance(refused.value, AuthenticationError)


def test_the_right_key_is_refused_too_while_its_prefix_is_throttled(db, principals, limit):
    """A throttle that let the right key through would check every guess.

    Covers: M15-REQ-02b"""
    reviewer = principals["reviewer"]
    guess(limit, db, wrong(reviewer), times=10)
    with pytest.raises(Throttled):
        authenticate_throttled(limit, db, reviewer.raw_key)


def test_another_key_still_works_while_one_is_throttled(db, principals, limit):
    """Covers: M15-REQ-02c"""
    guess(limit, db, wrong(principals["reviewer"]), times=10)
    principal, _ = authenticate_throttled(limit, db, principals["auditor"].raw_key)
    assert principal.name == "auditor-1"


def test_the_throttle_lifts_as_the_oldest_failure_ages_out(db, principals, limit, clock):
    """Covers: M15-REQ-02a, M15-REQ-03c"""
    reviewer = principals["reviewer"]
    guess(limit, db, wrong(reviewer), times=1)
    clock.now += 20
    guess(limit, db, wrong(reviewer), times=9)
    with pytest.raises(Throttled) as refused:
        authenticate_throttled(limit, db, reviewer.raw_key)
    assert refused.value.retry_after == 40

    clock.now += 39.5
    with pytest.raises(Throttled) as refused:
        authenticate_throttled(limit, db, reviewer.raw_key)
    assert refused.value.retry_after == 1  # never 0: "try again now" would be a lie

    clock.now += 0.5
    assert authenticate_throttled(limit, db, reviewer.raw_key)[0].name == "reviewer-1"
    # Nine failures are still inside the window: one more wrong guess refills it.
    guess(limit, db, wrong(reviewer), times=1)
    with pytest.raises(Throttled):
        authenticate_throttled(limit, db, reviewer.raw_key)


def test_an_invented_prefix_is_throttled_exactly_like_a_real_one(db, principals, limit):
    """Otherwise a 429 would mean "this prefix exists".

    Covers: M15-REQ-01b, ADR-0010"""
    invented = "cs_00000000_" + "x" * 43
    guess(limit, db, invented, times=10)
    with pytest.raises(Throttled) as for_invented:
        authenticate_throttled(limit, db, invented)
    guess(limit, db, wrong(principals["reviewer"]), times=10)
    with pytest.raises(Throttled) as for_real:
        authenticate_throttled(limit, db, wrong(principals["reviewer"]))
    assert str(for_invented.value) == str(for_real.value)
    assert for_invented.value.retry_after == for_real.value.retry_after


def test_every_reason_a_well_formed_key_fails_counts(db, principals, limit):
    """Revoked, expired and deactivated keys count like a wrong secret, so
    the throttle cannot be used to tell them apart.

    Covers: M15-REQ-01b"""
    admin = principals["admin"].principal.name
    revoked = principals["auditor"]
    revoke_key(db, revoked.key.id, expected_version=revoked.key.version, actor=admin)
    past = datetime.now(UTC) - timedelta(days=3)
    expired = issue_key(
        db, principals["agent"].principal.id, actor=admin, lifetime_days=1, now=past
    )
    inactive = principals["reviewer"]
    deactivate_principal(
        db, inactive.principal.id, expected_version=inactive.principal.version, actor=admin
    )
    for issued in (revoked, expired, inactive):
        guess(limit, db, issued.raw_key, times=10)
        with pytest.raises(Throttled):
            authenticate_throttled(limit, db, issued.raw_key)


@pytest.mark.parametrize("key", ["not-a-key", "", None, 7, "cs_short_x", "Bearer cs_"])
def test_a_malformed_key_is_refused_and_never_counted(db, principals, limit, key):
    """Covers: M15-REQ-01c"""
    for _ in range(25):
        with pytest.raises(AuthenticationError):
            authenticate_throttled(limit, db, key)
    assert limit.tracked() == 0


def test_a_success_counts_nothing_and_clears_nothing(db, principals, limit):
    """The count empties with time alone, so there is one rule to reason
    about: ten failures in a minute, whatever happened in between.

    Covers: M15-REQ-01d"""
    reviewer = principals["reviewer"]
    for _ in range(30):
        authenticate_throttled(limit, db, reviewer.raw_key)
    assert limit.tracked() == 0
    guess(limit, db, wrong(reviewer), times=9)
    authenticate_throttled(limit, db, reviewer.raw_key)
    guess(limit, db, wrong(reviewer), times=1)
    with pytest.raises(Throttled):
        authenticate_throttled(limit, db, reviewer.raw_key)


def test_a_throttled_attempt_is_logged_by_prefix_never_by_key(db, principals, limit, caplog):
    """Covers: M15-REQ-02e"""
    reviewer = principals["reviewer"]
    guess(limit, db, wrong(reviewer), times=10)
    caplog.clear()
    with caplog.at_level("WARNING", logger="countersign.auth"), pytest.raises(Throttled):
        authenticate_throttled(limit, db, reviewer.raw_key)
    (record,) = caplog.records
    assert record.getMessage() == "authentication throttled"
    assert (record.key_prefix, record.retry_after) == (reviewer.key.prefix, 60)
    assert reviewer.raw_key not in caplog.text
    # The secret alone, sliced by position: it can itself contain "_".
    secret = reviewer.raw_key[len("cs_00000000_") :]
    assert len(secret) == 43 and secret not in caplog.text


def test_cycling_through_prefixes_cannot_grow_the_table(clock):
    """Covers: M15-REQ-03b"""
    limit = GuessLimit(max_tracked=100, clock=clock)
    for number in range(250):
        limit.failed(f"{number:08x}")
    assert limit.tracked() == 100
    # The ones tracked longest made room; the newest are still counted.
    for _ in range(9):
        limit.failed(f"{249:08x}")
    assert limit.retry_after(f"{249:08x}") == 60
    assert limit.retry_after(f"{0:08x}") is None


def test_a_prefix_is_forgotten_once_its_failures_age_out(clock):
    """Covers: M15-REQ-03b"""
    limit = GuessLimit(clock=clock)
    limit.failed("abcdef12")
    assert limit.tracked() == 1
    clock.now += 60
    assert limit.retry_after("abcdef12") is None
    assert limit.tracked() == 0


def test_many_threads_guessing_at_once_are_counted_exactly(clock):
    """The dashboard and the API check keys on worker threads.

    Covers: M15-REQ-03a"""
    limit = GuessLimit(limit=10_000, clock=clock)
    start = threading.Barrier(8)

    def hammer():
        start.wait()
        for _ in range(500):
            limit.failed("abcdef12")
            limit.retry_after("abcdef12")

    threads = [threading.Thread(target=hammer) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert limit.retry_after("abcdef12") is None
    for _ in range(10_000 - 4000):
        limit.failed("abcdef12")
    assert limit.retry_after("abcdef12") == 60
