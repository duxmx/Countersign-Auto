"""Principals and their keys: creation, lifecycle and lookup (ADR-0010).

These functions do not check permissions; like the rest of the data layer
they take the acting principal's name as ``actor``. The guarded entry points
are in ``countersign.operations``. The one exception is ``bootstrap_admin``,
which has no principal to check: it works only while none exists.
"""

from __future__ import annotations

import hmac
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import NoReturn

from countersign.auth.keys import generate_key, hash_key, parse_prefix
from countersign.auth.permissions import Role
from countersign.db.audit import append_audit
from countersign.db.connection import raise_for_unmatched_update, transaction, utc_now
from countersign.db.errors import DataError, NotFoundError
from countersign.db.models import ApiKey, IssuedKey, Principal

log = logging.getLogger(__name__)


# Letters, digits, '.', '_' and '-', starting with a letter or digit (M10-REQ-03b).
# A name is printed in the dashboard and the audit log, so it must not be
# able to carry spaces, quotes or look-alike punctuation that would let it
# pass for another principal.
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


# How long a key lasts unless its issuer says otherwise, and the longest it
# may be made to last (ADR-0022).
DEFAULT_KEY_LIFETIME_DAYS = 90
MAX_KEY_LIFETIME_DAYS = 365


def stamp(at: datetime | None = None) -> str:
    """``at`` in the stored form, or the current time. Time is a parameter
    wherever it decides something, so tests move the clock, not sleep."""
    return utc_now() if at is None else at.astimezone(UTC).isoformat(timespec="microseconds")


class BootstrapRefused(DataError):
    """Bootstrap was attempted while principals already exist."""


class PrincipalNameRefused(DataError):
    """The name breaks the name rule, or another principal has it."""


class RecoveryRefused(DataError):
    """Recovery was attempted while an administrator can still act, or for
    a principal that is not an active administrator (ADR-0022)."""


# The audit actor for a recovery. Nobody authorized it, so no principal's
# name goes on it; the "!" is outside what a name may contain (``NAME``),
# so no principal can be created to pass for it.
RECOVERY_ACTOR = "local-recovery!"


class LockoutRefused(DataError):
    """The change would take the acting principal's own access away
    (ADR-0017): deactivating itself, or revoking its last working key."""


@dataclass(frozen=True)
class PrincipalKeys:
    """A principal and every key it has held, oldest first."""

    principal: Principal
    keys: tuple[ApiKey, ...]


class AuthenticationError(Exception):
    """The key does not identify an active principal.

    One message for every cause, so a caller cannot learn whether a key
    exists, was revoked, or belongs to someone deactivated.
    """

    def __init__(self) -> None:
        super().__init__("invalid API key")


def authenticate(
    conn: sqlite3.Connection, raw_key: object, *, now: datetime | None = None
) -> Principal:
    """The active principal holding ``raw_key``, or AuthenticationError."""
    return authenticate_key(conn, raw_key, now=now)[0]


def authenticate_key(
    conn: sqlite3.Connection, raw_key: object, *, now: datetime | None = None
) -> tuple[Principal, int]:
    """The active principal holding ``raw_key`` and the key's ID, or
    AuthenticationError. The dashboard binds a session to the key (ADR-0015).

    The prefix finds the row; the hash decides. Hashes are compared with
    ``hmac.compare_digest``, whose time does not depend on where two values
    first differ, so response timing does not leak the stored hash.
    """
    prefix = parse_prefix(raw_key) if isinstance(raw_key, str) else None
    if prefix is None:
        _refuse("malformed", None)
    row = conn.execute(
        "SELECT k.id AS key_id, k.key_hash, k.revoked_at, k.expires_at AS key_expires_at, p.*"
        " FROM api_keys AS k JOIN principals AS p ON p.id = k.principal_id"
        " WHERE k.prefix = ?",
        (prefix,),
    ).fetchone()
    if row is None:
        _refuse("unknown_prefix", prefix)
    if not hmac.compare_digest(hash_key(raw_key), row["key_hash"]):
        _refuse("wrong_secret", prefix)
    if row["revoked_at"] is not None:
        _refuse("revoked", prefix)
    if row["key_expires_at"] <= stamp(now):
        _refuse("expired", prefix)
    if not row["active"]:
        _refuse("inactive_principal", prefix)
    own = ("key_id", "key_hash", "revoked_at", "key_expires_at")
    values = {k: row[k] for k in row.keys() if k not in own}
    return Principal.from_row(values), row["key_id"]


def _refuse(reason: str, prefix: str | None) -> NoReturn:
    """Log why a key was refused, then refuse it with the one uniform error.

    The reason goes to the operator's log, never to the caller (ADR-0010).
    Only the prefix is logged: it identifies which key without being enough
    to use it. A malformed key is not logged at all, since it may be a real
    secret pasted into the wrong field (M5-REQ-05d).
    """
    log.warning("authentication failed", extra={"reason": reason, "key_prefix": prefix})
    raise AuthenticationError()


def get_principal(conn: sqlite3.Connection, principal_id: int) -> Principal:
    row = conn.execute("SELECT * FROM principals WHERE id = ?", (principal_id,)).fetchone()
    if row is None:
        raise NotFoundError("principal", principal_id)
    return Principal.from_row(row)


def get_api_key(conn: sqlite3.Connection, key_id: int) -> ApiKey:
    row = conn.execute("SELECT * FROM api_keys WHERE id = ?", (key_id,)).fetchone()
    if row is None:
        raise NotFoundError("api_key", key_id)
    return ApiKey.from_row(row)


def get_principal_by_name(conn: sqlite3.Connection, name: str) -> Principal:
    row = conn.execute("SELECT * FROM principals WHERE name = ?", (name,)).fetchone()
    if row is None:
        raise NotFoundError("principal", name)
    return Principal.from_row(row)


def get_api_key_by_prefix(conn: sqlite3.Connection, prefix: str) -> ApiKey:
    row = conn.execute("SELECT * FROM api_keys WHERE prefix = ?", (prefix,)).fetchone()
    if row is None:
        raise NotFoundError("api_key", prefix)
    return ApiKey.from_row(row)


def list_principals_with_keys(conn: sqlite3.Connection) -> list[PrincipalKeys]:
    """Every principal, oldest first, each with its keys, oldest first."""
    keys: dict[int, list[ApiKey]] = {}
    for row in conn.execute("SELECT * FROM api_keys ORDER BY id"):
        key = ApiKey.from_row(row)
        keys.setdefault(key.principal_id, []).append(key)
    return [
        PrincipalKeys(principal=p, keys=tuple(keys.get(p.id, ())))
        for p in (
            Principal.from_row(r) for r in conn.execute("SELECT * FROM principals ORDER BY id")
        )
    ]


def working_key_count(
    conn: sqlite3.Connection, principal_id: int, *, now: datetime | None = None
) -> int:
    """How many of the principal's keys work: not revoked and not expired."""
    return conn.execute(
        "SELECT count(*) FROM api_keys"
        " WHERE principal_id = ? AND revoked_at IS NULL AND expires_at > ?",
        (principal_id, stamp(now)),
    ).fetchone()[0]


def create_principal(conn: sqlite3.Connection, *, name: str, role: Role, actor: str) -> Principal:
    """Add a principal. Its name and role are fixed for life."""
    if not isinstance(name, str) or NAME.fullmatch(name) is None:
        raise PrincipalNameRefused(
            f"{name!r} is not a valid name: use 1 to 64 letters, digits, '.', '_' or '-',"
            " starting with a letter or digit"
        )
    role = Role(role)
    now = utc_now()
    with transaction(conn):
        if conn.execute("SELECT 1 FROM principals WHERE name = ?", (name,)).fetchone():
            raise PrincipalNameRefused(f"a principal named {name} already exists")
        row = conn.execute(
            "INSERT INTO principals (name, role, created_at, updated_at)"
            " VALUES (?, ?, ?, ?) RETURNING *",
            (name, role, now, now),
        ).fetchone()
        principal = Principal.from_row(row)
        append_audit(
            conn,
            actor=actor,
            action="principal.created",
            entity_type="principal",
            entity_id=principal.id,
            detail={"name": name, "role": role.value},
        )
    return principal


def issue_key(
    conn: sqlite3.Connection,
    principal_id: int,
    *,
    actor: str,
    lifetime_days: int = DEFAULT_KEY_LIFETIME_DAYS,
    now: datetime | None = None,
) -> IssuedKey:
    """Issue a new key. The returned ``raw_key`` is the only copy that will exist.

    The key expires ``lifetime_days`` from now, and that never changes
    (ADR-0022): a copy nobody remembers stops working by itself.
    """
    if (
        isinstance(lifetime_days, bool)
        or not isinstance(lifetime_days, int)
        or not 1 <= lifetime_days <= MAX_KEY_LIFETIME_DAYS
    ):
        raise DataError(f"a key lasts 1 to {MAX_KEY_LIFETIME_DAYS} days, not {lifetime_days!r}")
    raw_key, prefix = generate_key()
    issued = datetime.now(UTC) if now is None else now.astimezone(UTC)
    created = stamp(issued)
    expires = stamp(issued + timedelta(days=lifetime_days))
    with transaction(conn):
        principal = get_principal(conn, principal_id)
        if not principal.active:
            raise DataError(f"principal {principal.name} is deactivated")
        row = conn.execute(
            "INSERT INTO api_keys"
            " (principal_id, prefix, key_hash, created_at, updated_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?) RETURNING *",
            (principal_id, prefix, hash_key(raw_key), created, created, expires),
        ).fetchone()
        key = ApiKey.from_row(row)
        append_audit(
            conn,
            actor=actor,
            action="api_key.issued",
            entity_type="api_key",
            entity_id=key.id,
            detail={"prefix": prefix, "principal": principal.name, "expires_at": expires},
        )
    return IssuedKey(principal=principal, key=key, raw_key=raw_key)


def revoke_key(
    conn: sqlite3.Connection, key_id: int, *, expected_version: int, actor: str
) -> ApiKey:
    """Revoke a key. The row stays, so audit entries that cite it still resolve."""
    now = utc_now()
    with transaction(conn):
        row = conn.execute(
            "UPDATE api_keys SET revoked_at = ?, version = version + 1, updated_at = ?"
            " WHERE id = ? AND version = ? AND revoked_at IS NULL"
            " RETURNING *",
            (now, now, key_id, expected_version),
        ).fetchone()
        if row is None:
            raise_for_unmatched_update(
                conn,
                table="api_keys",
                entity_type="api_key",
                entity_id=key_id,
                expected_version=expected_version,
            )
        key = ApiKey.from_row(row)
        append_audit(
            conn,
            actor=actor,
            action="api_key.revoked",
            entity_type="api_key",
            entity_id=key_id,
            detail={"prefix": key.prefix},
        )
    return key


def deactivate_principal(
    conn: sqlite3.Connection, principal_id: int, *, expected_version: int, actor: str
) -> Principal:
    """Stop a principal acting. Its keys stop working; its history stays."""
    with transaction(conn):
        row = conn.execute(
            "UPDATE principals SET active = 0, version = version + 1, updated_at = ?"
            " WHERE id = ? AND version = ? AND active = 1"
            " RETURNING *",
            (utc_now(), principal_id, expected_version),
        ).fetchone()
        if row is None:
            raise_for_unmatched_update(
                conn,
                table="principals",
                entity_type="principal",
                entity_id=principal_id,
                expected_version=expected_version,
            )
        principal = Principal.from_row(row)
        append_audit(
            conn,
            actor=actor,
            action="principal.deactivated",
            entity_type="principal",
            entity_id=principal_id,
            detail={"name": principal.name},
        )
    return principal


def bootstrap_admin(
    conn: sqlite3.Connection, *, name: str, now: datetime | None = None
) -> IssuedKey:
    """Create the first administrator and its key, on an empty system only.

    Nobody exists yet to authorize the first administrator, so this is the one
    unguarded way in. Refusing it once any principal exists means it can never
    be used to mint a second administrator.
    """
    with transaction(conn):
        if conn.execute("SELECT 1 FROM principals LIMIT 1").fetchone() is not None:
            raise BootstrapRefused("principals already exist; ask an administrator")
        admin = create_principal(conn, name=name, role=Role.ADMIN, actor=name)
        return issue_key(conn, admin.id, actor=name, now=now)


def recover_admin_key(
    conn: sqlite3.Connection,
    *,
    name: str,
    lifetime_days: int = DEFAULT_KEY_LIFETIME_DAYS,
    now: datetime | None = None,
) -> IssuedKey:
    """Issue a key to an active administrator when no administrator can act.

    Every key expires (ADR-0022), and no rule about who may do what can
    refuse the passing of time. Once the last administrator key has expired
    nobody can issue another, so this is the second unguarded way in, after
    bootstrap, and it is as narrow: it works only while no active
    administrator holds a working key, and only restores an administrator
    that already exists. The check and the issue share one transaction.
    """
    with transaction(conn):
        able = conn.execute(
            "SELECT p.name FROM principals AS p JOIN api_keys AS k ON k.principal_id = p.id"
            " WHERE p.role = ? AND p.active = 1 AND k.revoked_at IS NULL AND k.expires_at > ?"
            " ORDER BY p.id LIMIT 1",
            (Role.ADMIN, stamp(now)),
        ).fetchone()
        if able is not None:
            raise RecoveryRefused(
                f"administrator {able['name']} still has a working key; ask them for one"
            )
        row = conn.execute("SELECT * FROM principals WHERE name = ?", (name,)).fetchone()
        target = None if row is None else Principal.from_row(row)
        if target is None or target.role != Role.ADMIN or not target.active:
            raise RecoveryRefused("recovery issues a key only to an active administrator")
        issued = issue_key(
            conn, target.id, actor=RECOVERY_ACTOR, lifetime_days=lifetime_days, now=now
        )
        append_audit(
            conn,
            actor=RECOVERY_ACTOR,
            action="api_key.recovered",
            entity_type="api_key",
            entity_id=issued.key.id,
            detail={"prefix": issued.key.prefix, "principal": target.name},
        )
    return issued
