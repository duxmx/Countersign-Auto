"""This database's identity, for keys that must be unique beyond it."""

from __future__ import annotations

import sqlite3


def ticket_key(conn: sqlite3.Connection, action_id: int) -> str:
    """The idempotency key a ticket for ``action_id`` is filed under (ADR-0011).

    Action ids restart at 1 in every database, so the key carries this
    database's random id: without it, two databases filing into one ticket
    system would find each other's tickets instead of filing their own. An
    action older than that id keeps the key it may already have used, so a
    retry after an upgrade still finds its ticket.
    """
    install_id, first_keyed = conn.execute(
        "SELECT install_id, first_keyed_action FROM installation"
    ).fetchone()
    if action_id < first_keyed:
        return f"countersign-action-{action_id}"
    return f"countersign-{install_id}-action-{action_id}"
