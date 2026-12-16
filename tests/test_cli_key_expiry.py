"""Key expiry on the command line (M14). Nothing here waits for a clock:
keys that must be old are issued with an earlier ``now``."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest

from countersign import __main__ as cli
from countersign.auth.principals import (
    RECOVERY_ACTOR,
    AuthenticationError,
    authenticate,
    bootstrap_admin,
    get_principal_by_name,
    issue_key,
)
from countersign.config import Settings
from countersign.db import connect, list_audit
from countersign.logs import ROOT_LOGGER


@pytest.fixture(autouse=True)
def _restore_logger():
    """The commands configure the package logger; put it back afterwards."""
    logger = logging.getLogger(ROOT_LOGGER)
    saved = (list(logger.handlers), logger.level, logger.propagate)
    yield
    logger.handlers[:], logger.level, logger.propagate = saved


def keys_from(output: str) -> dict[str, str]:
    keys = {}
    for line in output.splitlines():
        label, _, key = line.partition(": ")
        if label.endswith(")") and key.startswith("cs_"):
            keys[label.split(" ")[0]] = key
    return keys


def day(at: datetime) -> str:
    return at.strftime("%Y-%m-%d")


@pytest.fixture
def path(tmp_path):
    return tmp_path / "countersign.db"


@pytest.fixture
def init_output(path, capsys) -> str:
    assert cli.main(["init", "--with-demo-principals"], settings=Settings(db_path=path)) == 0
    return capsys.readouterr().out


@pytest.fixture
def run(path, capsys):
    """Run a command under ``key``; return ``(exit code, stdout, stderr)``."""

    def run(*argv: str, key: str | None = None):
        code = cli.main(list(argv), settings=Settings(db_path=path, admin_api_key=key))
        out, err = capsys.readouterr()
        return code, out, err

    return run


@pytest.fixture
def db(path):
    conn = connect(path)
    yield conn
    conn.close()


def test_init_says_when_its_keys_expire(init_output):
    """Covers: M14-REQ-03a"""
    expected = day(datetime.now(UTC) + timedelta(days=90))
    assert f"Each key expires {expected}" in init_output
    assert len(keys_from(init_output)) == 5


def test_issuing_prints_the_expiry_and_takes_a_lifetime(run, init_output, db):
    """Covers: M14-REQ-01a, M14-REQ-03a"""
    admin = keys_from(init_output)["admin"]
    for argv, days in (
        (("keys", "issue", "agent"), 90),
        (("keys", "issue", "agent", "--days", "7"), 7),
        (("principals", "add", "jo", "--role", "reviewer", "--days", "365"), 365),
    ):
        code, out, _ = run(*argv, key=admin)
        assert code == 0
        assert f"It expires {day(datetime.now(UTC) + timedelta(days=days))}" in out
        (key,) = keys_from(out).values()
        authenticate(db, key)
        with pytest.raises(AuthenticationError):
            authenticate(db, key, now=datetime.now(UTC) + timedelta(days=days, minutes=1))


@pytest.mark.parametrize("days", ["0", "-5", "366"])
def test_a_lifetime_outside_one_day_to_a_year_issues_nothing(run, init_output, db, days):
    """Covers: M14-REQ-01a"""
    admin = keys_from(init_output)["admin"]
    before = db.execute("SELECT count(*) FROM api_keys").fetchone()[0]
    for argv in (
        ("keys", "issue", "agent", "--days", days),
        ("principals", "add", "jo", "--role", "reviewer", "--days", days),
    ):
        code, out, err = run(*argv, key=admin)
        assert code == 1
        assert "1 to 365 days" in err and "cs_" not in out
    assert db.execute("SELECT count(*) FROM api_keys").fetchone()[0] == before
    assert db.execute("SELECT count(*) FROM principals WHERE name = 'jo'").fetchone()[0] == 0


def test_the_list_shows_each_keys_expiry_and_marks_the_urgent_ones(run, init_output, db):
    """Covers: M14-REQ-03b"""
    admin = keys_from(init_output)["admin"]
    agent = get_principal_by_name(db, "agent")
    now = datetime.now(UTC)
    old = issue_key(db, agent.id, actor="admin", lifetime_days=1, now=now - timedelta(days=3))
    soon = issue_key(db, agent.id, actor="admin", lifetime_days=10)
    code, out, _ = run("principals", "list", key=admin)
    assert code == 0
    lines = {line.split()[1]: line for line in out.splitlines() if line.startswith("  key ")}
    assert f"EXPIRED {day(now - timedelta(days=2))}" in lines[old.key.prefix]
    assert f"expires {day(now + timedelta(days=10))}" in lines[soon.key.prefix]
    assert "(soon: issue its replacement)" in lines[soon.key.prefix]
    ordinary = [
        line for prefix, line in lines.items() if prefix not in (old.key.prefix, soon.key.prefix)
    ]
    assert len(ordinary) == 5
    for line in ordinary:
        assert f"expires {day(now + timedelta(days=90))}" in line
        assert "soon" not in line and "EXPIRED" not in line
    assert old.raw_key not in out and soon.raw_key not in out


def test_a_revoked_key_is_listed_as_revoked_not_by_its_expiry(run, init_output):
    """Covers: M14-REQ-03b"""
    keys = keys_from(init_output)
    prefix = keys["auditor"].split("_")[1]
    assert run("keys", "revoke", prefix, key=keys["admin"])[0] == 0
    _, out, _ = run("principals", "list", key=keys["admin"])
    (line,) = [row for row in out.splitlines() if prefix in row]
    assert "revoked " in line and "expires" not in line


# Recovery --------------------------------------------------------------------------


def test_recover_is_refused_while_an_administrator_key_works(run, init_output, db):
    """With or without a key in the environment: it reads none.

    Covers: M14-REQ-05b, ADR-0022"""
    before = db.execute("SELECT count(*) FROM api_keys").fetchone()[0]
    for key in (None, keys_from(init_output)["admin"]):
        code, out, err = run("keys", "recover", "admin", key=key)
        assert code == 1
        assert "still has a working key" in err
        assert out == ""
    assert db.execute("SELECT count(*) FROM api_keys").fetchone()[0] == before


def test_recover_restores_the_administrator_whose_key_expired(run, db):
    """The whole way back: the old key is dead, no key is in the
    environment, and the command prints one that works.

    Covers: M14-REQ-05a, M14-REQ-05d, ADR-0022"""
    old = bootstrap_admin(db, name="admin", now=datetime.now(UTC) - timedelta(days=100))
    assert run("principals", "list", key=old.raw_key)[0] == 2

    code, out, err = run("keys", "recover", "admin")
    assert code == 0, err
    assert "Recovered admin. The audit log records this." in out
    assert f"It expires {day(datetime.now(UTC) + timedelta(days=90))}" in out
    new = keys_from(out)["admin"]
    assert run("principals", "list", key=new)[0] == 0
    last = list_audit(db)[-1]
    assert (last.action, last.actor) == ("api_key.recovered", RECOVERY_ACTOR)

    code, out, err = run("keys", "recover", "admin")
    assert code == 1 and out == ""


def test_recover_gives_a_key_only_to_an_administrator_that_exists(run, db):
    """Covers: M14-REQ-05b"""
    bootstrap_admin(db, name="admin", now=datetime.now(UTC) - timedelta(days=100))
    code, out, err = run("keys", "recover", "nobody")
    assert code == 1
    assert "only to an active administrator" in err
    assert out == ""
