"""Dashboard sessions, held server-side and bound to a key (ADR-0015).

The browser keeps a random token; the database keeps its SHA-256 hash, so
a copy of the table cannot be replayed as cookies. Every lookup re-checks
the session, the key and the principal, so a revoked key, a deactivated
principal, an expired session or a signed-out one stops working at once.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from countersign.auth.principals import authenticate_key
from countersign.db.audit import append_audit
from countersign.db.connection import raise_for_unmatched_update, transaction, utc_now
from countersign.db.models import Principal

SESSION_TTL = timedelta(hours=8)
ENTITY = "web_session"


@dataclass(frozen=True)
class WebSession:
    id: int
    principal: Principal
    api_key_id: int
    csrf_token: str
    expires_at: str
    version: int


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def sign_in(
    conn: sqlite3.Connection, raw_key: object, *, now: datetime | None = None
) -> tuple[str, WebSession]:
    """Start a session for the holder of ``raw_key``; return the token for the
    cookie and the session. Raises AuthenticationError for a bad key."""
    principal, key_id = authenticate_key(conn, raw_key)
    started = now or datetime.now(UTC)
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    created = started.isoformat(timespec="microseconds")
    expires = (started + SESSION_TTL).isoformat(timespec="microseconds")
    with transaction(conn):
        row = conn.execute(
            "INSERT INTO web_sessions (token_hash, api_key_id, principal_id, csrf_token,"
            " created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
            (_hash(token), key_id, principal.id, csrf, created, expires),
        ).fetchone()
        append_audit(
            conn,
            actor=principal.name,
            action="session.start",
            entity_type=ENTITY,
            entity_id=row["id"],
            detail={"api_key_id": key_id},
        )
    return token, WebSession(row["id"], principal, key_id, csrf, expires, 1)


def current_session(
    conn: sqlite3.Connection, token: str | None, *, now: datetime | None = None
) -> WebSession | None:
    """The live session for ``token``, or None. Live means not ended, not
    expired, its key not revoked and its principal active."""
    if not token:
        return None
    at = (now or datetime.now(UTC)).isoformat(timespec="microseconds")
    row = conn.execute(
        "SELECT s.id AS session_id, s.api_key_id, s.csrf_token, s.expires_at,"
        " s.version AS session_version, p.*"
        " FROM web_sessions AS s"
        " JOIN api_keys AS k ON k.id = s.api_key_id"
        " JOIN principals AS p ON p.id = s.principal_id"
        " WHERE s.token_hash = ? AND s.ended_at IS NULL AND s.expires_at > ?"
        " AND k.revoked_at IS NULL AND p.active = 1",
        (_hash(token), at),
    ).fetchone()
    if row is None:
        return None
    own = {"session_id", "api_key_id", "csrf_token", "expires_at", "session_version"}
    principal = Principal.from_row({k: row[k] for k in row.keys() if k not in own})
    return WebSession(
        row["session_id"],
        principal,
        row["api_key_id"],
        row["csrf_token"],
        row["expires_at"],
        row["session_version"],
    )


def sign_out(conn: sqlite3.Connection, session: WebSession) -> None:
    """End ``session``. Version-checked, so ending it twice is a conflict."""
    with transaction(conn):
        ended = conn.execute(
            "UPDATE web_sessions SET ended_at = ?, version = version + 1"
            " WHERE id = ? AND version = ? AND ended_at IS NULL RETURNING id",
            (utc_now(), session.id, session.version),
        ).fetchone()
        if ended is None:
            raise_for_unmatched_update(
                conn,
                table="web_sessions",
                entity_type=ENTITY,
                entity_id=session.id,
                expected_version=session.version,
            )
        append_audit(
            conn,
            actor=session.principal.name,
            action="session.end",
            entity_type=ENTITY,
            entity_id=session.id,
        )
