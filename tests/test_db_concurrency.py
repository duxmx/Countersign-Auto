"""ADR-0003 under pressure: concurrent reviewers, and a guard on future SQL."""

import ast
import re
import threading
from pathlib import Path

import pytest

from countersign.db import (
    ActionStatus,
    ConflictError,
    connect,
    decide_action,
    get_action,
    ingest_request,
    list_audit,
    propose_action,
)

SRC = Path(__file__).resolve().parents[1] / "src"
UPDATE = re.compile(r"\bUPDATE\s+\w+\s+SET\b", re.IGNORECASE)
# A positional (?) or named (:name) parameter; both bind the caller's version.
VERSION_GUARD = re.compile(r"\bWHERE\b[\s\S]*\bversion\s*=\s*(\?|:\w+)", re.IGNORECASE)

ROUNDS = 10


def _race(path, action_id):
    """Two reviewers, each on its own connection, read the action and then
    decide it at the same moment. Returns each reviewer's outcome."""
    barrier = threading.Barrier(2, timeout=10)
    outcomes = {}

    def reviewer(name, decision):
        conn = connect(path)
        try:
            seen = get_action(conn, action_id)
            barrier.wait()  # both have read the same version before either writes
            decide_action(
                conn,
                action_id,
                expected_version=seen.version,
                decision=decision,
                decided_by=name,
            )
            outcomes[name] = "won"
        except ConflictError:
            outcomes[name] = "conflict"
        finally:
            conn.close()

    threads = [
        threading.Thread(target=reviewer, args=("reviewer-a", ActionStatus.APPROVED)),
        threading.Thread(target=reviewer, args=("reviewer-b", ActionStatus.REJECTED)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return outcomes


def test_two_reviewers_race_and_exactly_one_wins(db, tmp_path):
    """Both reviewers saw the action pending; only one decision lands.

    SQLite admits one writer at a time, so this cannot show two writes in
    parallel. It shows what matters: the losing reviewer read the same version
    as the winner and is refused by the version check instead of overwriting.
    Repeated so the result does not depend on which thread happens to win.

    Covers: M1-REQ-03b, ADR-0003
    """
    request_id = ingest_request(
        db,
        source_message_id="<race@example.com>",
        sender="s@example.com",
        subject="s",
        body="b",
        received_at="2026-12-11T09:00:00+00:00",
        actor="ingestion",
    ).request.id
    for _ in range(ROUNDS):
        action = propose_action(
            db, request_id=request_id, kind="create_ticket", payload={}, proposed_by="agent"
        )
        outcomes = _race(tmp_path / "countersign.db", action.id)

        assert sorted(outcomes.values()) == ["conflict", "won"]
        winner = next(name for name, outcome in outcomes.items() if outcome == "won")
        final = get_action(db, action.id)
        assert final.decided_by == winner
        assert final.version == 2
        decisions = [
            e
            for e in list_audit(db, entity_type="action", entity_id=action.id)
            if e.action in {"action.approved", "action.rejected"}
        ]
        assert [e.actor for e in decisions] == [winner]


def _sql_strings(path):
    """Every string literal in a Python file, f-strings with their fixed parts.

    Adjacent literals are already joined by the parser, so a statement split
    across lines is seen whole.
    """
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value
        elif isinstance(node, ast.JoinedStr):
            yield "".join(
                part.value
                for part in node.values
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
            )


def _unguarded_updates(text):
    found, unguarded = 0, []
    for statement in text.split(";"):
        if UPDATE.search(statement):
            found += 1
            if not VERSION_GUARD.search(statement):
                unguarded.append(" ".join(statement.split()))
    return found, unguarded


def _scan_source():
    found, unguarded = 0, []
    for path in sorted(SRC.rglob("*")):
        if path.suffix == ".py":
            texts = list(_sql_strings(path))
        elif path.suffix == ".sql":
            texts = [path.read_text(encoding="utf-8")]
        else:
            continue
        for text in texts:
            n, bad = _unguarded_updates(text)
            found += n
            unguarded += [f"{path.relative_to(SRC)}: {b}" for b in bad]
    return found, unguarded


def test_every_update_statement_is_version_checked():
    """No UPDATE anywhere in src/ may skip the version condition.

    This guards code that does not exist yet: the previous prototype's two
    unguarded writes were each added later, by code that "could not race".

    Covers: M1-REQ-03d, ADR-0003
    """
    found, unguarded = _scan_source()
    assert found >= 3, "the scan found too few UPDATEs to be looking in the right place"
    assert unguarded == []


@pytest.mark.parametrize(
    ("sql", "flagged"),
    [
        ("UPDATE proposed_actions SET status = 'x' WHERE id = ?", True),
        ("UPDATE proposed_actions SET status = 'x'", True),
        ("UPDATE t SET a = 1 WHERE id = ? AND version = ?", False),
        ("UPDATE t SET a = 1 WHERE id = :id AND version = :version", False),
        ("UPDATE t SET version = :version WHERE id = :id", True),
        ("CREATE TRIGGER t BEFORE UPDATE ON audit_log BEGIN SELECT 1; END", False),
    ],
)
def test_update_scan_flags_what_it_should(sql, flagged):
    """The scanner itself is tested, so a passing scan means something.

    Covers: M1-REQ-03d
    """
    _, unguarded = _unguarded_updates(sql)
    assert bool(unguarded) is flagged
