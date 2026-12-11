"""Connections, transactions and schema migrations.

Connections run in autocommit mode and every write goes through
``transaction()``, which takes SQLite's write lock up front with
``BEGIN IMMEDIATE``. A deferred transaction would only ask for the lock at its
first write, and could then fail halfway through with ``database is locked``
instead of waiting its turn.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from countersign.db.errors import ConflictError, NotFoundError, SchemaTooNewError

# How long a writer waits for another writer before giving up.
BUSY_TIMEOUT_MS = 5_000

_MIGRATION_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


def connect(path: Path | str) -> sqlite3.Connection:
    """Open the database at ``path``, configured and migrated to the current schema."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=True)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    # Readers see the last commit while a writer works, so the dashboard never
    # blocks the agent and the reverse.
    conn.execute("PRAGMA journal_mode = WAL")
    # Off by default in SQLite, per connection.
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn)
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run the block as one write transaction, or join the one already open.

    Joining lets a caller group several data-layer calls into one unit; the
    outermost block decides whether everything commits or rolls back.
    """
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        # Some errors (RAISE(ROLLBACK), a full disk) end the transaction themselves.
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _migrations() -> list[tuple[int, str]]:
    folder = resources.files("countersign.db") / "migrations"
    found = []
    for entry in folder.iterdir():
        match = _MIGRATION_NAME.match(entry.name)
        if match:
            found.append((int(match.group(1)), entry.read_text(encoding="utf-8")))
    found.sort()
    numbers = [n for n, _ in found]
    if numbers != list(range(1, len(numbers) + 1)):
        raise RuntimeError(f"migrations must be numbered 1..n without gaps, found {numbers}")
    return found


def schema_version() -> int:
    """The schema version this code produces: the highest migration number."""
    return len(_migrations())


def migrate(conn: sqlite3.Connection) -> int:
    """Apply every migration newer than the database's version; return the new version.

    Each migration and its version bump commit together, so a failure leaves
    the database at the last version that fully applied.
    """
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    migrations = _migrations()
    if current > len(migrations):
        raise SchemaTooNewError(found=current, supported=len(migrations))
    for number, sql in migrations[current:]:
        try:
            conn.executescript(f"BEGIN IMMEDIATE;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
        except sqlite3.Error:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    return len(migrations)


def utc_now() -> str:
    """Current time as a UTC ISO-8601 string; these sort correctly as text."""
    return datetime.now(UTC).isoformat(timespec="microseconds")


def raise_for_unmatched_update(
    conn: sqlite3.Connection,
    *,
    table: str,
    entity_type: str,
    entity_id: int,
    expected_version: int,
) -> None:
    """Explain why a version-checked UPDATE matched no row, by raising.

    Called only after an UPDATE changed nothing: the row is either missing
    (NotFoundError) or no longer in the state the caller read (ConflictError):
    a newer version, or the same version in a status the change does not
    allow, such as executing an action that was never approved.
    ``table`` is always a constant from this package, never caller input.
    """
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (entity_id,)).fetchone()
    if row is None:
        raise NotFoundError(entity_type, entity_id)
    current = dict(row)
    raise ConflictError(
        entity_type, entity_id, expected_version, current["version"], current.get("status")
    )
