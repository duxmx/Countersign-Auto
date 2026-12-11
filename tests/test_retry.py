"""The retry helper: when to try again, and when to stop."""

from __future__ import annotations

import pytest

from countersign.retry import RetriesExhausted, RetryPolicy, TransientFailure, retry_call


class Recorder:
    """A fake clock: records every sleep instead of waiting."""

    def __init__(self) -> None:
        self.sleeps: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.sleeps.append(seconds)


def failing(times: int, *, retry_after: float | None = None, then: object = "ok"):
    calls: list[int] = []

    def fn(attempt: int):
        calls.append(attempt)
        if len(calls) <= times:
            raise TransientFailure(f"boom {attempt}", retry_after=retry_after)
        return then

    fn.calls = calls  # type: ignore[attr-defined]
    return fn


def test_success_needs_no_retry():
    """Covers: M5-REQ-03a"""
    sleep = Recorder()
    assert retry_call(failing(0), sleep=sleep) == "ok"
    assert sleep.sleeps == []


def test_transient_failures_are_retried_until_success():
    """Covers: M5-REQ-03a"""
    sleep = Recorder()
    fn = failing(2)
    assert retry_call(fn, RetryPolicy(attempts=4), sleep=sleep, rand=lambda: 1.0) == "ok"
    assert fn.calls == [1, 2, 3]
    assert len(sleep.sleeps) == 2


def test_attempts_are_bounded():
    """Covers: M5-REQ-03a"""
    sleep = Recorder()
    fn = failing(10)
    with pytest.raises(RetriesExhausted) as caught:
        retry_call(fn, RetryPolicy(attempts=3), sleep=sleep, rand=lambda: 1.0)
    assert fn.calls == [1, 2, 3]
    assert caught.value.attempts == 3
    assert not caught.value.gave_up_early
    assert "boom 3" in str(caught.value)
    # No sleep after the last attempt: nothing would follow it.
    assert len(sleep.sleeps) == 2


def test_backoff_doubles_up_to_the_cap():
    """With jitter at its maximum, the delays are the exponential bound.

    Covers: M5-REQ-03a
    """
    sleep = Recorder()
    policy = RetryPolicy(attempts=6, base_delay=0.5, max_delay=3.0)
    with pytest.raises(RetriesExhausted):
        retry_call(failing(10), policy, sleep=sleep, rand=lambda: 1.0)
    assert sleep.sleeps == [0.5, 1.0, 2.0, 3.0, 3.0]


def test_jitter_scales_the_delay_down():
    """Full jitter: the delay is a random fraction of the bound.

    Covers: M5-REQ-03a
    """
    sleep = Recorder()
    with pytest.raises(RetriesExhausted):
        retry_call(failing(10), RetryPolicy(attempts=3), sleep=sleep, rand=lambda: 0.25)
    assert sleep.sleeps == [0.125, 0.25]


def test_retry_after_replaces_the_backoff():
    """Covers: M5-REQ-03b"""
    sleep = Recorder()
    retry_call(failing(1, retry_after=7.0), sleep=sleep, rand=lambda: 1.0)
    assert sleep.sleeps == [7.0]


def test_retry_after_beyond_the_policy_gives_up_without_waiting():
    """Covers: M5-REQ-03b"""
    sleep = Recorder()
    fn = failing(1, retry_after=120.0)
    with pytest.raises(RetriesExhausted) as caught:
        retry_call(fn, RetryPolicy(max_retry_after=30.0), sleep=sleep)
    assert caught.value.gave_up_early
    assert caught.value.retry_after == 120.0
    assert fn.calls == [1]
    assert sleep.sleeps == []


def test_other_exceptions_are_not_retried():
    """Whether a failure is safe to repeat is the caller's decision: anything
    it did not mark transient passes through on the first attempt.

    Covers: M5-REQ-03c, ADR-0011
    """
    calls: list[int] = []

    def fn(attempt: int):
        calls.append(attempt)
        raise ValueError("permanent")

    with pytest.raises(ValueError, match="permanent"):
        retry_call(fn, sleep=Recorder())
    assert calls == [1]


def test_retries_are_logged(caplog):
    """Covers: M5-REQ-05c"""
    with caplog.at_level("WARNING", logger="countersign.retry"):
        retry_call(failing(1), sleep=Recorder(), rand=lambda: 1.0)
    (record,) = caplog.records
    assert record.getMessage() == "retrying"
    assert record.attempt == 1
    assert record.reason == "boom 1"


@pytest.mark.parametrize(
    "kwargs",
    [{"attempts": 0}, {"base_delay": -1}, {"max_delay": -1}, {"max_retry_after": -1}],
)
def test_nonsense_policies_are_refused(kwargs):
    """Covers: M5-REQ-03a"""
    with pytest.raises(ValueError):
        RetryPolicy(**kwargs)


def test_default_backoff_is_at_most_three_and_a_half_seconds():
    """docs/connectors.md states this figure; this keeps it true.

    Covers: M5-REQ-03a
    """
    sleep = Recorder()
    with pytest.raises(RetriesExhausted):
        retry_call(failing(10), sleep=sleep, rand=lambda: 1.0)
    assert sum(sleep.sleeps) == 3.5
