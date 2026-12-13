"""Reference numbers people use to talk about records.

Built from the ID alone, so every place that has only the ID, such as the
audit trail, prints the same number as the pages and the drafted ticket.
"""

from __future__ import annotations


def request_ref(request_id: int) -> str:
    """A request's accession number, as a lab would print it."""
    return f"VR-{request_id:04d}"


def action_ref(action_id: int) -> str:
    return f"A-{action_id:04d}"
