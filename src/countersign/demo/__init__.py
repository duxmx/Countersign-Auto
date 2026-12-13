"""Synthetic demo data: the twelve sample vendor-request emails.

Every address and message ID is on the reserved ``.example`` domain
(RFC 2606), so nothing here can be mistaken for a real request. The tests
use the same file as their labelled data set.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from countersign.connectors import InboundEmail
from countersign.connectors.mock import MockMailbox

SAMPLES_PATH = Path(__file__).parent / "sample_emails.json"


def load_samples() -> list[dict[str, Any]]:
    """The samples, each with its ``email`` and hand-checked ``expected`` facts."""
    return json.loads(SAMPLES_PATH.read_text(encoding="utf-8"))["emails"]


def sample_mailbox(now: datetime) -> MockMailbox:
    """A mock inbox holding the twelve samples, received a minute apart and
    ending at ``now``. The message IDs are fixed, so running the demo again
    ingests nothing new (ADR-0002)."""
    samples = load_samples()
    first = now - timedelta(minutes=len(samples) - 1)
    return MockMailbox(
        InboundEmail(**sample["email"], received_at=first + timedelta(minutes=n))
        for n, sample in enumerate(samples)
    )
