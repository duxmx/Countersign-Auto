"""The twelve sample emails as an inbox, shared by the agent and CLI tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from countersign.connectors import InboundEmail
from countersign.connectors.mock import MockMailbox

SAMPLES = json.loads(
    (Path(__file__).parents[1] / "data" / "sample_emails.json").read_text(encoding="utf-8")
)["emails"]
T0 = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


def sample_inbox() -> MockMailbox:
    """The twelve samples, a minute apart, plus a deliberate resend of the
    first: the same message delivered twice, as a mail system may."""
    messages = [
        InboundEmail(**sample["email"], received_at=T0 + timedelta(minutes=n))
        for n, sample in enumerate(SAMPLES)
    ]
    return MockMailbox([*messages, messages[0]])
