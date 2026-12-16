"""Dashboard sessions, held server-side (ADR-0015, ADR-0020).

A session is started either with a key or, with single sign-on, with a
Microsoft account's link to a principal. The browser keeps a random token;
the database keeps its SHA-256 hash, so a copy of the table cannot be
replayed as cookies. Every lookup re-checks the session, whichever of the
key or the link started it, and the principal, so a revoked key, an ended
link, a deactivated principal, an expired session or a signed-out one stops
working at once.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from countersign.auth.identities import PrincipalIdentity
from countersign.auth.principals import AuthenticationError, authenticate_key, get_principal
from countersign.auth.throttle import GuessLimit, authenticate_throttled
from countersign.db.audit import append_audit
from countersign.db.connection import raise_for_unmatched_update, transaction, utc_now
from countersign.db.models import Principal

SESSION_TTL = timedelta(hours=8)
ENTITY = "web_session"


@dataclass(frozen=True)
class WebSession:
    id: int
    principal: Principal
    # Exactly one is set: what the session was started with.
    api_key_id: int | None
    identity_id: int | None
    csrf_token: str
    expires_at: str
    version: int


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def sign_in(
    conn: sqlite3.Connection,
    raw_key: object,
    *,
    now: datetime | None = None,
    limit: GuessLimit | None = None,
) -> tuple[str, WebSession]:
    """Start a session for the holder of ``raw_key``; return the token for the
    cookie and the session. Raises AuthenticationError for a bad key, and
    ``Throttled`` when ``limit`` says its prefix has had too many wrong
    guesses lately (ADR-0023)."""
    if limit is None:
        principal, key_id = authenticate_key(conn, raw_key, now=now)
    else:
        principal, key_id = authenticate_throttled(limit, conn, raw_key, now=now)
    return _start(conn, principal, key_id=key_id, identity_id=None, now=now)


def sign_in_with_identity(
    conn: sqlite3.Connection, identity: PrincipalIdentity, *, now: datetime | None = None
) -> tuple[str, WebSession]:
    """Start a session for a Microsoft account Microsoft has just vouched
    for, through its link. Refused, as a bad key is, if the link has ended
    or its principal is deactivated."""
    row = conn.execute(
        "SELECT unlinked_at FROM principal_identities WHERE id = ?", (identity.id,)
    ).fetchone()
    principal = get_principal(conn, identity.principal_id)
    if row is None or row["unlinked_at"] is not None or not principal.active:
        raise AuthenticationError
    return _start(conn, principal, key_id=None, identity_id=identity.id, now=now)


def _start(
    conn: sqlite3.Connection,
    principal: Principal,
    *,
    key_id: int | None,
    identity_id: int | None,
    now: datetime | None,
) -> tuple[str, WebSession]:
    started = now or datetime.now(UTC)
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    created = started.isoformat(timespec="microseconds")
    expires = (started + SESSION_TTL).isoformat(timespec="microseconds")
    detail: dict[str, object] = (
        {"method": "key", "api_key_id": key_id}
        if key_id is not None
        else {"method": "microsoft", "identity_id": identity_id}
    )
    with transaction(conn):
        row = conn.execute(
            "INSERT INTO web_sessions (token_hash, api_key_id, identity_id, principal_id,"
            " csrf_token, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (_hash(token), key_id, identity_id, principal.id, csrf, created, expires),
        ).fetchone()
        append_audit(
            conn,
            actor=principal.name,
            action="session.start",
            entity_type=ENTITY,
            entity_id=row["id"],
            detail=detail,
        )
    return token, WebSession(row["id"], principal, key_id, identity_id, csrf, expires, 1)


def current_session(
    conn: sqlite3.Connection, token: str | None, *, now: datetime | None = None
) -> WebSession | None:
    """The live session for ``token``, or None. Live means not ended, not
    expired, its key not revoked or expired or its link not ended, and its
    principal active."""
    if not token:
        return None
    at = (now or datetime.now(UTC)).isoformat(timespec="microseconds")
    row = conn.execute(
        "SELECT s.id AS session_id, s.api_key_id, s.identity_id, s.csrf_token,"
        " s.expires_at, s.version AS session_version, p.*"
        " FROM web_sessions AS s"
        " JOIN principals AS p ON p.id = s.principal_id"
        " LEFT JOIN api_keys AS k ON k.id = s.api_key_id"
        " LEFT JOIN principal_identities AS i ON i.id = s.identity_id"
        " WHERE s.token_hash = ? AND s.ended_at IS NULL AND s.expires_at > ?"
        " AND p.active = 1"
        " AND ((k.id IS NOT NULL AND k.revoked_at IS NULL AND k.expires_at > ?)"
        "   OR (i.id IS NOT NULL AND i.unlinked_at IS NULL))",
        (_hash(token), at, at),
    ).fetchone()
    if row is None:
        return None
    own = {
        "session_id",
        "api_key_id",
        "identity_id",
        "csrf_token",
        "expires_at",
        "session_version",
    }
    principal = Principal.from_row({k: row[k] for k in row.keys() if k not in own})
    return WebSession(
        row["session_id"],
        principal,
        row["api_key_id"],
        row["identity_id"],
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
