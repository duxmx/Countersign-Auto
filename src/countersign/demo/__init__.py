"""Synthetic demo data: the twelve sample vendor-request emails.

Every address and message ID is on the reserved ``.example`` domain
(RFC 2606), so nothing here can be mistaken for a real request. The tests
use the same file as their labelled data set.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SAMPLES_PATH = Path(__file__).parent / "sample_emails.json"


def load_samples() -> list[dict[str, Any]]:
    """The samples, each with its ``email`` and hand-checked ``expected`` facts."""
    return json.loads(SAMPLES_PATH.read_text(encoding="utf-8"))["emails"]
