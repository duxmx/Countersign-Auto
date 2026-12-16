"""The principal and key commands (M10).

Run through ``main(argv)`` in process, against a database in ``tmp_path``.
"""

from __future__ import annotations

import dataclasses
import logging
import sqlite3

import pytest

from countersign import __main__ as cli
from countersign.auth import Role
from countersign.auth.principals import AuthenticationError, authenticate
from countersign.config import SECRET_ENV_VARS, Settings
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


@pytest.fixture
def keys(tmp_path, capsys) -> dict[str, str]:
    settings = Settings(db_path=tmp_path / "countersign.db")
    assert cli.main(["init", "--with-demo-principals"], settings=settings) == 0
    return keys_from(capsys.readouterr().out)


@pytest.fixture
def run(tmp_path, keys, capsys):
    """Run a command with a key (the admin's unless given); return
    ``(exit code, stdout, stderr)``."""

    def run(*argv: str, key: str | None = keys["admin"]):
        settings = Settings(db_path=tmp_path / "countersign.db", admin_api_key=key)
        code = cli.main(list(argv), settings=settings)
        out, err = capsys.readouterr()
        return code, out, err

    return run


@pytest.fixture
def db(tmp_path):
    conn = connect(tmp_path / "countersign.db")
    yield conn
    conn.close()


def works(db, key: str) -> bool:
    try:
        authenticate(db, key)
    except AuthenticationError:
        return False
    return True


def prefix_of(key: str) -> str:
    return key.split("_")[1]


# Authentication ----------------------------------------------------------------


def test_no_admin_key_exits_2_and_says_which_variable(run):
    """Covers: M10-REQ-01a, M10-REQ-06a"""
    code, out, err = run("principals", "list", key=None)
    assert code == 2 and out == ""
    assert "COUNTERSIGN_ADMIN_API_KEY" in err


def test_a_key_that_does_not_authenticate_exits_2_with_one_message(run, keys):
    """Covers: M10-REQ-01b"""
    revoked = keys["auditor"]
    assert run("keys", "revoke", prefix_of(revoked))[0] == 0
    messages = set()
    for bad in ("not-a-key", "cs_00000000_" + "a" * 43, revoked):
        code, _, err = run("principals", "list", key=bad)
        assert code == 2
        messages.add(err.strip().splitlines()[-1])
    assert messages == {"error: invalid API key"}


@pytest.mark.parametrize("role", ["agent", "reviewer", "auditor"])
def test_a_key_without_principal_manage_exits_2(run, keys, role):
    """Covers: M10-REQ-01b"""
    code, out, err = run("principals", "list", key=keys[role])
    assert code == 2 and out == ""
    assert "administrator's key" in err


def test_the_admin_key_is_a_secret_like_the_others(keys):
    """Cleared before every test, kept out of repr, stripped from logs.

    Covers: M10-REQ-01c"""
    assert "COUNTERSIGN_ADMIN_API_KEY" in SECRET_ENV_VARS
    settings = Settings(admin_api_key=keys["admin"])
    assert keys["admin"] not in repr(settings)
    assert keys["admin"] in settings.secret_values()


def test_the_admin_key_never_reaches_the_output(run, keys):
    """Covers: M10-REQ-01c"""
    for argv in (("principals", "list"), ("keys", "revoke", "00000000"), ("keys", "issue", "x")):
        _, out, err = run(*argv)
        assert keys["admin"] not in out + err


# Listing -----------------------------------------------------------------------


def test_list_shows_every_principal_and_key_by_prefix(run, keys):
    """Covers: M10-REQ-02a"""
    code, out, _ = run("principals", "list")
    assert code == 0
    for name, key in keys.items():
        assert name in out
        assert f"key {prefix_of(key)}  issued " in out
    lines = out.splitlines()
    reviewer = next(line for line in lines if line.startswith("reviewer "))
    assert reviewer.split() == ["reviewer", "reviewer", "active"]


def test_list_never_shows_a_hash_or_a_key(run, keys, db):
    """Covers: M10-REQ-02b"""
    _, out, _ = run("principals", "list")
    for key in keys.values():
        assert key not in out
    for (stored,) in db.execute("SELECT key_hash FROM api_keys"):
        assert stored not in out


def test_list_shows_revocation_and_deactivation(run, keys):
    """Covers: M10-REQ-02a"""
    run("keys", "revoke", prefix_of(keys["auditor"]))
    run("principals", "deactivate", "reviewer")
    _, out, _ = run("principals", "list")
    assert f"key {prefix_of(keys['auditor'])}" in out
    assert "revoked " in out
    assert "deactivated" in out


# Adding and deactivating ---------------------------------------------------------


def test_add_prints_a_working_key_once(run, db):
    """Covers: M10-REQ-03a, M10-REQ-04d"""
    code, out, _ = run("principals", "add", "jo.rivera", "--role", "reviewer")
    assert code == 0
    key = keys_from(out)["jo.rivera"]
    assert "(reviewer):" in out
    principal = authenticate(db, key)
    assert principal.role == Role.REVIEWER
    assert key not in "\n".join(db.iterdump())
    entries = [e for e in list_audit(db) if e.action in ("principal.created", "api_key.issued")]
    assert entries[-1].actor == "admin" and entries[-2].actor == "admin"


@pytest.mark.parametrize("name", ["jo rivera", ".x", "a" * 65])
def test_add_refuses_an_invalid_name_and_creates_nothing(run, db, name):
    """Covers: M10-REQ-03b, M10-REQ-06a"""
    before = db.execute("SELECT count(*) FROM principals").fetchone()[0]
    code, out, err = run("principals", "add", name, "--role", "auditor")
    assert code == 1 and out == ""
    assert err.startswith("error:") and "Traceback" not in err
    assert db.execute("SELECT count(*) FROM principals").fetchone()[0] == before


def test_add_refuses_a_name_in_use(run):
    """Covers: M10-REQ-03b, M10-REQ-06a"""
    code, _, err = run("principals", "add", "reviewer", "--role", "reviewer")
    assert code == 1
    assert "already exists" in err


def test_add_refuses_an_unknown_role(run):
    """Covers: M10-REQ-03a"""
    with pytest.raises(SystemExit):
        run("principals", "add", "someone", "--role", "superuser")


def test_deactivate_stops_every_key_of_that_principal(run, keys, db):
    """Covers: M10-REQ-03c"""
    _, out, _ = run("keys", "issue", "reviewer")
    second = keys_from(out)["reviewer"]
    code, out, _ = run("principals", "deactivate", "reviewer")
    assert code == 0 and "Deactivated reviewer" in out
    assert not works(db, keys["reviewer"]) and not works(db, second)


def test_deactivate_refuses_yourself_unknown_names_and_repeats(run):
    """Covers: M10-REQ-05a, M10-REQ-06a"""
    assert run("principals", "deactivate", "admin")[0] == 1
    assert run("principals", "deactivate", "nobody")[0] == 1
    assert run("principals", "deactivate", "auditor")[0] == 0
    code, _, err = run("principals", "deactivate", "auditor")
    assert code == 1 and "already deactivated" in err


# Keys ------------------------------------------------------------------------------


def test_issue_adds_a_key_and_keeps_the_old_one(run, keys, db):
    """Covers: M10-REQ-04a"""
    code, out, _ = run("keys", "issue", "agent")
    assert code == 0
    assert works(db, keys_from(out)["agent"]) and works(db, keys["agent"])


def test_issue_refuses_a_deactivated_principal(run):
    """Covers: M10-REQ-04a, M10-REQ-06a"""
    run("principals", "deactivate", "auditor")
    code, out, err = run("keys", "issue", "auditor")
    assert code == 1 and keys_from(out) == {}
    assert "deactivated" in err


def test_revoke_stops_the_key_at_its_next_use(run, keys, db):
    """Covers: M10-REQ-04b, M10-REQ-04d"""
    code, out, _ = run("keys", "revoke", prefix_of(keys["reviewer"]))
    assert code == 0 and "Revoked key" in out
    assert not works(db, keys["reviewer"])
    assert list_audit(db)[-1].action == "api_key.revoked"
    assert list_audit(db)[-1].actor == "admin"


def test_revoke_refuses_unknown_repeated_and_own_last(run, keys):
    """Covers: M10-REQ-04b, M10-REQ-05b, M10-REQ-06a"""
    assert run("keys", "revoke", "00000000")[0] == 1
    assert run("keys", "revoke", prefix_of(keys["agent"]))[0] == 0
    code, _, err = run("keys", "revoke", prefix_of(keys["agent"]))
    assert code == 1 and "already revoked" in err
    code, _, err = run("keys", "revoke", prefix_of(keys["admin"]))
    assert code == 1 and "last working key" in err


def test_a_whole_key_given_as_a_prefix_is_refused_and_not_echoed(run, keys, db):
    """Someone pastes a key where the prefix goes. It is refused, and not
    printed back to the terminal.

    Covers: M10-REQ-04b, M10-REQ-06b"""
    code, out, err = run("keys", "revoke", keys["reviewer"])
    assert code == 1
    assert keys["reviewer"] not in out + err
    assert "prefix" in err
    assert works(db, keys["reviewer"])


def test_rotating_your_own_key_end_to_end(run, keys, db):
    """Covers: M10-REQ-04c, M10-REQ-05b"""
    _, out, _ = run("keys", "issue", "admin")
    new = keys_from(out)["admin"]
    assert run("keys", "revoke", prefix_of(keys["admin"]), key=new)[0] == 0
    assert not works(db, keys["admin"])
    assert run("principals", "list", key=new)[0] == 0


# Errors ------------------------------------------------------------------------------


def test_a_newer_database_is_an_error_line_not_a_traceback(tmp_path, keys, capsys):
    """Covers: M10-REQ-06c"""
    path = tmp_path / "countersign.db"
    raw = sqlite3.connect(path)
    raw.execute("PRAGMA user_version = 99")
    raw.commit()
    raw.close()
    for argv in (["principals", "list"], ["agent", "--once"], ["web"], ["init"]):
        settings = Settings(db_path=path, admin_api_key=keys["admin"], agent_api_key=keys["agent"])
        assert cli.main(argv, settings=settings, serve=lambda *_: None) == 2, argv
        err = capsys.readouterr().err
        assert "\nerror: database schema version 99" in "\n" + err, argv
        assert "Traceback" not in err


def test_init_with_an_invalid_admin_name_is_an_error_line(tmp_path, capsys):
    """Covers: M10-REQ-03b, M10-REQ-06b"""
    settings = Settings(db_path=tmp_path / "countersign.db")
    assert cli.main(["init", "--admin-name", "root admin"], settings=settings) == 1
    err = capsys.readouterr().err
    assert err.startswith("error:") and "Traceback" not in err


def test_settings_carry_the_admin_key_from_the_environment(monkeypatch, keys):
    """Covers: M10-REQ-01a"""
    monkeypatch.setenv("COUNTERSIGN_ADMIN_API_KEY", keys["admin"])
    assert Settings().admin_api_key == keys["admin"]
    assert dataclasses.replace(Settings(), admin_api_key=None).admin_api_key is None


# Enrolment and unlinking (M13) -----------------------------------------------------

TENANT = "11111111-2222-3333-4444-555555555555"
ALICE = "aaaaaaaa-0000-0000-0000-000000000001"


def _code_from(out: str) -> str:
    return next(line for line in out.splitlines() if len(line) == 23 and line.count("-") == 3)


def test_enrol_prints_a_code_that_links_once(run, db):
    """Covers: M13-REQ-05a, M13-REQ-05b"""
    from countersign.auth.identities import EnrolmentRefused, redeem_enrolment_code

    code, out, _ = run("principals", "enrol", "reviewer")
    assert code == 0
    assert "shown once and works once" in out
    typed = _code_from(out)
    linked = redeem_enrolment_code(
        db, typed, tenant_id=TENANT, object_id=ALICE, username="alice@example.test"
    )
    assert linked.linked_by == "reviewer"
    with pytest.raises(EnrolmentRefused):
        redeem_enrolment_code(
            db, typed, tenant_id=TENANT, object_id=ALICE, username="alice@example.test"
        )


def test_enrol_again_cancels_the_last_code(run, db):
    """Covers: M13-REQ-05a"""
    from countersign.auth.identities import EnrolmentRefused, redeem_enrolment_code

    first = _code_from(run("principals", "enrol", "auditor")[1])
    second = _code_from(run("principals", "enrol", "auditor")[1])
    account = {"tenant_id": TENANT, "object_id": ALICE, "username": "a"}
    with pytest.raises(EnrolmentRefused):
        redeem_enrolment_code(db, first, **account)
    assert redeem_enrolment_code(db, second, **account)


@pytest.mark.parametrize(
    ("name", "message"),
    [("agent", "only people sign in with Microsoft"), ("nobody", "not found")],
)
def test_enrol_refuses_an_agent_or_an_unknown_name(run, name, message):
    """Covers: M13-REQ-04e"""
    code, out, err = run("principals", "enrol", name)
    assert code == 1
    assert out == ""
    assert message in err and err.startswith("error:")


def test_enrol_needs_an_administrator(run, keys):
    """Covers: M13-REQ-05a, M10-REQ-01b"""
    code, out, err = run("principals", "enrol", "reviewer", key=keys["reviewer"])
    assert code == 2
    assert out == ""
    assert "administrator's key" in err


def test_the_code_is_never_stored_or_logged(run, db, caplog):
    """Covers: M13-REQ-05a"""
    _, out, _ = run("principals", "enrol", "reviewer")
    typed = _code_from(out)
    assert typed not in "\n".join(db.iterdump())
    assert typed not in caplog.text
    assert all(typed not in str(entry.detail) for entry in list_audit(db))


def test_list_shows_the_link_and_unlink_removes_it(run, db):
    """Covers: M13-REQ-05d, M13-REQ-05e"""
    from countersign.auth.identities import redeem_enrolment_code

    typed = _code_from(run("principals", "enrol", "reviewer")[1])
    redeem_enrolment_code(
        db, typed, tenant_id=TENANT, object_id=ALICE, username="alice@example.test"
    )
    _, out, _ = run("principals", "list")
    lines = out.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("reviewer "))
    assert lines[at + 1].startswith("  microsoft alice@example.test  linked ")
    assert ALICE not in out

    code, out, _ = run("principals", "unlink", "reviewer")
    assert code == 0
    assert "Unlinked reviewer from alice@example.test" in out
    assert "microsoft " not in run("principals", "list")[1]
    actions = [e.action for e in list_audit(db)]
    assert actions[-1] == "identity.unlinked"


def test_unlink_refuses_someone_not_linked(run):
    """Covers: M13-REQ-05d"""
    code, _, err = run("principals", "unlink", "auditor")
    assert code == 1
    assert "not linked" in err
