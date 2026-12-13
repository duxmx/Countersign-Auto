"""The twelve sample emails as an inbox, shared by the agent and CLI tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from countersign.connectors import InboundEmail
from countersign.connectors.mock import MockMailbox
from countersign.demo import load_samples

SAMPLES = load_samples()
T0 = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


def sample_inbox() -> MockMailbox:
    """The twelve samples, a minute apart, plus a deliberate resend of the
    first: the same message delivered twice, as a mail system may."""
    messages = [
        InboundEmail(**sample["email"], received_at=T0 + timedelta(minutes=n))
        for n, sample in enumerate(SAMPLES)
    ]
    return MockMailbox([*messages, messages[0]])
