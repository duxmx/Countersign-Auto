"""Microsoft accounts linked to principals, and how a link is made (M13).

Microsoft proves who someone is; it grants nothing here. A Microsoft
account is known by its tenant and object ID, which never change, not by
its email address or user name, which can be changed or handed to someone
else. It reaches a principal only through a link, and a link is made only
with a one-time enrolment code an administrator issued for that principal
(ADR-0020).

A sign-in attempt is one browser's trip to Microsoft and back. Its state,
nonce and PKCE verifier stay on the server; the browser holds a random
token whose hash names the attempt, as it does for sessions (ADR-0015).

Like the rest of the data layer, nothing here checks permissions; the
guarded entry points are in ``countersign.operations``.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, NoReturn

from countersign.auth.permissions import Role
from countersign.auth.principals import get_principal
from countersign.db.audit import append_audit
from countersign.db.connection import raise_for_unmatched_update, transaction
from countersign.db.errors import DataError, NotFoundError
from countersign.db.models import Principal

log = logging.getLogger(__name__)

ENROLMENT_TTL = timedelta(hours=24)
ATTEMPT_TTL = timedelta(minutes=10)
CODE_TRIES = 5

GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

# Crockford's base32: no I, L, O or U, so a code read aloud or copied by
# hand is not mistaken for another. 20 characters carry 100 bits.
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_CODE_LENGTH = 20
_TYPED = str.maketrans({"I": "1", "L": "1", "O": "0"})


class IdentityRefused(DataError):
    """The link cannot be made: the account or the principal is already
    linked, the principal is an agent or deactivated, or the IDs are not
    Microsoft's."""


class EnrolmentRefused(DataError):
    """The enrolment code did not link the account.

    One message for every cause, as for keys (ADR-0010): whoever typed it
    learns nothing about which codes exist. The log says which cause.
    """

    def __init__(self) -> None:
        super().__init__("that enrolment code did not work")


@dataclass(frozen=True)
class PrincipalIdentity:
    """A Microsoft account linked, now or once, to a principal."""

    id: int
    principal_id: int
    tenant_id: str
    object_id: str
    username: str
    linked_at: str
    linked_by: str
    unlinked_at: str | None
    unlinked_by: str | None
    version: int

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> PrincipalIdentity:
        return cls(**dict(row))


@dataclass(frozen=True)
class IssuedEnrolmentCode:
    """A code at the moment of issue: the only time it exists in clear, so it
    is left out of ``repr``."""

    id: int
    principal: Principal
    expires_at: str
    code: str = field(repr=False)


@dataclass(frozen=True)
class SignInAttempt:
    """One trip to Microsoft and back. The secrets in it never reach the
    browser except ``state``, which travels in the URL by design."""

    id: int
    state: str
    nonce: str = field(repr=False)
    code_verifier: str = field(repr=False)
    created_at: str
    expires_at: str
    returned_at: str | None
    tenant_id: str | None
    object_id: str | None
    username: str | None
    code_tries: int
    ended_at: str | None
    version: int

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> SignInAttempt:
        values = dict(row)
        values.pop("token_hash")
        return cls(**values)

    @property
    def holds_account(self) -> bool:
        """Microsoft said who this is, and they have no link yet."""
        return self.object_id is not None


def _at(now: datetime | None) -> datetime:
    return now or datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="microseconds")


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _check_ids(tenant_id: str, object_id: str) -> None:
    if not (GUID.fullmatch(tenant_id) and GUID.fullmatch(object_id)):
        raise IdentityRefused("a Microsoft account is a tenant ID and an object ID, both GUIDs")


# Links ------------------------------------------------------------------------


def get_identity(conn: sqlite3.Connection, identity_id: int) -> PrincipalIdentity:
    row = conn.execute("SELECT * FROM principal_identities WHERE id = ?", (identity_id,)).fetchone()
    if row is None:
        raise NotFoundError("identity", identity_id)
    return PrincipalIdentity.from_row(row)


def find_link(conn: sqlite3.Connection, tenant_id: str, object_id: str) -> PrincipalIdentity | None:
    """The account's live link, or None. Whether its principal is still
    active is the caller's question: a session asks it on every request."""
    row = conn.execute(
        "SELECT * FROM principal_identities"
        " WHERE tenant_id = ? AND object_id = ? AND unlinked_at IS NULL",
        (tenant_id, object_id),
    ).fetchone()
    return None if row is None else PrincipalIdentity.from_row(row)


def link_of(conn: sqlite3.Connection, principal_id: int) -> PrincipalIdentity | None:
    """The principal's live link, or None."""
    row = conn.execute(
        "SELECT * FROM principal_identities WHERE principal_id = ? AND unlinked_at IS NULL",
        (principal_id,),
    ).fetchone()
    return None if row is None else PrincipalIdentity.from_row(row)


def _linkable(conn: sqlite3.Connection, principal_id: int) -> Principal:
    principal = get_principal(conn, principal_id)
    if principal.role == Role.AGENT:
        raise IdentityRefused(f"{principal.name} is an agent; only people sign in with Microsoft")
    if not principal.active:
        raise IdentityRefused(f"principal {principal.name} is deactivated")
    return principal


def link_identity(
    conn: sqlite3.Connection,
    principal_id: int,
    *,
    tenant_id: str,
    object_id: str,
    username: str,
    actor: str,
    now: datetime | None = None,
) -> PrincipalIdentity:
    """Link a Microsoft account to a principal. Each may hold one live link
    (M13-REQ-04d); the database refuses a second either way."""
    _check_ids(tenant_id, object_id)
    with transaction(conn):
        principal = _linkable(conn, principal_id)
        if find_link(conn, tenant_id, object_id) is not None:
            raise IdentityRefused("that Microsoft account is already linked to a principal")
        if link_of(conn, principal_id) is not None:
            raise IdentityRefused(f"{principal.name} is already linked to a Microsoft account")
        row = conn.execute(
            "INSERT INTO principal_identities"
            " (principal_id, tenant_id, object_id, username, linked_at, linked_by)"
            " VALUES (?, ?, ?, ?, ?, ?) RETURNING *",
            (principal_id, tenant_id, object_id, username, _iso(_at(now)), actor),
        ).fetchone()
        identity = PrincipalIdentity.from_row(row)
        append_audit(
            conn,
            actor=actor,
            action="identity.linked",
            entity_type="identity",
            entity_id=identity.id,
            detail={"principal": principal.name, "username": username},
        )
    return identity


def unlink_identity(
    conn: sqlite3.Connection,
    identity_id: int,
    *,
    expected_version: int,
    actor: str,
    now: datetime | None = None,
) -> PrincipalIdentity:
    """End a link. Its sessions stop on their next request, because every
    request re-checks the link (M13-REQ-06a). The principal can enrol again."""
    with transaction(conn):
        row = conn.execute(
            "UPDATE principal_identities"
            " SET unlinked_at = ?, unlinked_by = ?, version = version + 1"
            " WHERE id = ? AND version = ? AND unlinked_at IS NULL RETURNING *",
            (_iso(_at(now)), actor, identity_id, expected_version),
        ).fetchone()
        if row is None:
            raise_for_unmatched_update(
                conn,
                table="principal_identities",
                entity_type="identity",
                entity_id=identity_id,
                expected_version=expected_version,
            )
        identity = PrincipalIdentity.from_row(row)
        append_audit(
            conn,
            actor=actor,
            action="identity.unlinked",
            entity_type="identity",
            entity_id=identity_id,
            detail={
                "principal": get_principal(conn, identity.principal_id).name,
                "username": identity.username,
            },
        )
    return identity


# Enrolment codes ----------------------------------------------------------------


def _new_code() -> str:
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(_CODE_LENGTH))
    return "-".join(raw[i : i + 5] for i in range(0, _CODE_LENGTH, 5))


def normalise_code(typed: object) -> str | None:
    """The code as stored, from what a person typed: case, spaces and dashes
    ignored, and I, L and O read as the digits they look like. None if it
    cannot be one of our codes."""
    if not isinstance(typed, str):
        return None
    code = re.sub(r"[\s-]", "", typed).upper().translate(_TYPED)
    if len(code) != _CODE_LENGTH or any(c not in _ALPHABET for c in code):
        return None
    return code


def issue_enrolment_code(
    conn: sqlite3.Connection, principal_id: int, *, actor: str, now: datetime | None = None
) -> IssuedEnrolmentCode:
    """Issue a one-time code for the principal's next Microsoft sign-in.

    Only its hash is stored. Any code still open for the principal is
    cancelled in the same transaction, so at most one works at a time.
    """
    code = _new_code()
    issued = _at(now)
    with transaction(conn):
        principal = _linkable(conn, principal_id)
        if link_of(conn, principal_id) is not None:
            raise IdentityRefused(
                f"{principal.name} is already linked to a Microsoft account; unlink it first"
            )
        cancelled = []
        for open_code in conn.execute(
            "SELECT id, version FROM enrolment_codes"
            " WHERE principal_id = ? AND used_at IS NULL AND cancelled_at IS NULL",
            (principal_id,),
        ).fetchall():
            _close_code(conn, _CANCEL_CODE, open_code["id"], open_code["version"], issued)
            cancelled.append(open_code["id"])
        expires = _iso(issued + ENROLMENT_TTL)
        row = conn.execute(
            "INSERT INTO enrolment_codes"
            " (principal_id, code_hash, created_at, created_by, expires_at)"
            " VALUES (?, ?, ?, ?, ?) RETURNING id",
            (principal_id, _hash(normalise_code(code) or ""), _iso(issued), actor, expires),
        ).fetchone()
        detail: dict[str, Any] = {"principal": principal.name, "expires_at": expires}
        if cancelled:
            detail["cancelled"] = cancelled
        append_audit(
            conn,
            actor=actor,
            action="enrolment_code.issued",
            entity_type="enrolment_code",
            entity_id=row["id"],
            detail=detail,
        )
    return IssuedEnrolmentCode(row["id"], principal, expires, code)


# Written out in full, not built from a column name, so every UPDATE in the
# source carries its version check where the guard test can see it.
_USE_CODE = (
    "UPDATE enrolment_codes SET used_at = ?, version = version + 1"
    " WHERE id = ? AND version = ? AND used_at IS NULL AND cancelled_at IS NULL"
    " RETURNING id"
)
_CANCEL_CODE = (
    "UPDATE enrolment_codes SET cancelled_at = ?, version = version + 1"
    " WHERE id = ? AND version = ? AND used_at IS NULL AND cancelled_at IS NULL"
    " RETURNING id"
)


def _close_code(
    conn: sqlite3.Connection, sql: str, code_id: int, version: int, at: datetime
) -> None:
    if conn.execute(sql, (_iso(at), code_id, version)).fetchone() is None:
        raise_for_unmatched_update(
            conn,
            table="enrolment_codes",
            entity_type="enrolment_code",
            entity_id=code_id,
            expected_version=version,
        )


def _refuse_code(reason: str) -> NoReturn:
    log.info("enrolment refused", extra={"reason": reason})
    raise EnrolmentRefused


def redeem_enrolment_code(
    conn: sqlite3.Connection,
    typed: object,
    *,
    tenant_id: str,
    object_id: str,
    username: str,
    now: datetime | None = None,
) -> PrincipalIdentity:
    """Use a code to link the account Microsoft vouched for to the code's
    principal. The person is the actor: they enrolled themselves, with a
    code an administrator issued, and both steps are in the audit log."""
    at = _at(now)
    code = normalise_code(typed)
    if code is None:
        _refuse_code("not shaped like a code")
    with transaction(conn):
        row = conn.execute(
            "SELECT * FROM enrolment_codes WHERE code_hash = ?", (_hash(code),)
        ).fetchone()
        if row is None:
            _refuse_code("unknown code")
        if row["used_at"] is not None:
            _refuse_code("code already used")
        if row["cancelled_at"] is not None:
            _refuse_code("code cancelled by a newer one")
        if row["expires_at"] <= _iso(at):
            _refuse_code("code expired")
        principal = get_principal(conn, row["principal_id"])
        if not principal.active:
            _refuse_code("principal deactivated")
        if find_link(conn, tenant_id, object_id) is not None:
            _refuse_code("account already linked")
        _close_code(conn, _USE_CODE, row["id"], row["version"], at)
        try:
            return link_identity(
                conn,
                principal.id,
                tenant_id=tenant_id,
                object_id=object_id,
                username=username,
                actor=principal.name,
                now=at,
            )
        except IdentityRefused as refused:
            _refuse_code(str(refused))


# Sign-in attempts ---------------------------------------------------------------


def start_attempt(
    conn: sqlite3.Connection, *, now: datetime | None = None
) -> tuple[str, SignInAttempt]:
    """A new attempt and the token for the browser's cookie."""
    token = secrets.token_urlsafe(32)
    started = _at(now)
    with transaction(conn):
        row = conn.execute(
            "INSERT INTO sign_in_attempts"
            " (token_hash, state, nonce, code_verifier, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?) RETURNING *",
            (
                _hash(token),
                secrets.token_urlsafe(32),
                secrets.token_urlsafe(32),
                # 64 characters, inside PKCE's 43 to 128 (RFC 7636).
                secrets.token_urlsafe(48),
                _iso(started),
                _iso(started + ATTEMPT_TTL),
            ),
        ).fetchone()
    return token, SignInAttempt.from_row(row)


def current_attempt(
    conn: sqlite3.Connection, token: str | None, *, now: datetime | None = None
) -> SignInAttempt | None:
    """The browser's open attempt: not ended and not expired. None otherwise."""
    if not token:
        return None
    row = conn.execute(
        "SELECT * FROM sign_in_attempts"
        " WHERE token_hash = ? AND ended_at IS NULL AND expires_at > ?",
        (_hash(token), _iso(_at(now))),
    ).fetchone()
    return None if row is None else SignInAttempt.from_row(row)


_RETURNED = (
    "UPDATE sign_in_attempts SET returned_at = ?, version = version + 1"
    " WHERE id = ? AND version = ? AND ended_at IS NULL AND returned_at IS NULL"
    " RETURNING *"
)
_HOLD = (
    "UPDATE sign_in_attempts SET tenant_id = ?, object_id = ?, username = ?,"
    " version = version + 1"
    " WHERE id = ? AND version = ? AND ended_at IS NULL AND returned_at IS NOT NULL"
    " AND tenant_id IS NULL RETURNING *"
)
_TRY = (
    "UPDATE sign_in_attempts SET code_tries = ?, ended_at = ?, version = version + 1"
    " WHERE id = ? AND version = ? AND ended_at IS NULL RETURNING *"
)
_END = (
    "UPDATE sign_in_attempts SET ended_at = ?, version = version + 1"
    " WHERE id = ? AND version = ? AND ended_at IS NULL RETURNING *"
)


def _update_attempt(
    conn: sqlite3.Connection, attempt: SignInAttempt, sql: str, values: tuple[Any, ...]
) -> SignInAttempt:
    with transaction(conn):
        row = conn.execute(sql, (*values, attempt.id, attempt.version)).fetchone()
        if row is None:
            raise_for_unmatched_update(
                conn,
                table="sign_in_attempts",
                entity_type="sign_in_attempt",
                entity_id=attempt.id,
                expected_version=attempt.version,
            )
    return SignInAttempt.from_row(row)


def mark_returned(
    conn: sqlite3.Connection, attempt: SignInAttempt, state: object, *, now: datetime | None = None
) -> SignInAttempt | None:
    """Record that Microsoft sent the browser back with ``state``. None, and
    the attempt is spent, if the state is not this attempt's or it has
    already come back once: a replayed or forged callback starts nothing."""
    if attempt.returned_at is not None:
        return None
    if not isinstance(state, str) or not hmac.compare_digest(
        state.encode("utf-8"), attempt.state.encode("utf-8")
    ):
        end_attempt(conn, attempt, now=now)
        return None
    return _update_attempt(conn, attempt, _RETURNED, (_iso(_at(now)),))


def hold_account(
    conn: sqlite3.Connection,
    attempt: SignInAttempt,
    *,
    tenant_id: str,
    object_id: str,
    username: str,
) -> SignInAttempt:
    """Keep the account Microsoft vouched for while its owner types an
    enrolment code. It grants nothing until the code links it."""
    _check_ids(tenant_id, object_id)
    if attempt.returned_at is None:
        raise DataError("an attempt holds an account only after Microsoft sent it back")
    return _update_attempt(
        conn,
        attempt,
        _HOLD,
        (tenant_id, object_id, username),
    )


def count_code_try(
    conn: sqlite3.Connection, attempt: SignInAttempt, *, now: datetime | None = None
) -> SignInAttempt:
    """Count a wrong code. The fifth ends the attempt (M13-REQ-05c)."""
    tries = attempt.code_tries + 1
    ended = _iso(_at(now)) if tries >= CODE_TRIES else None
    return _update_attempt(conn, attempt, _TRY, (tries, ended))


def end_attempt(
    conn: sqlite3.Connection, attempt: SignInAttempt, *, now: datetime | None = None
) -> SignInAttempt:
    """Finish the attempt, whatever the outcome; it cannot be used again."""
    return _update_attempt(conn, attempt, _END, (_iso(_at(now)),))
