import pytest

from countersign.config import CREDENTIAL_ENV_VARS, SECRET_ENV_VARS
from countersign.db import connect


@pytest.fixture(autouse=True)
def _no_credentials(monkeypatch):
    """Run every test as if no credentials exist, whatever the shell exports.

    Settings reads the environment when it is built, so without this a
    developer with a real API key exported would get live network calls from
    the suite. Covers: M0-REQ-03a, ADR-0006
    """
    for name in (*CREDENTIAL_ENV_VARS, *SECRET_ENV_VARS, *CONNECTOR_TUNING):
        monkeypatch.delenv(name, raising=False)


# Not credentials, but they change what a connector sends, so a value left in
# a developer's shell must not change what the tests see.
CONNECTOR_TUNING = ("COUNTERSIGN_SERVICENOW_TABLE", "COUNTERSIGN_SERVICENOW_PRIORITIES")


@pytest.fixture
def db(tmp_path):
    """A fresh, migrated database file per test.

    A file rather than ``:memory:`` so WAL mode and multi-connection tests
    behave as they do in use, and in ``tmp_path`` so no test touches ``data/``.
    """
    conn = connect(tmp_path / "countersign.db")
    yield conn
    conn.close()


@pytest.fixture
def principals(db):
    """One active principal per role, each with one key.

    Returns ``{role_name: IssuedKey}``. The admin is created by bootstrap,
    the rest by that admin, as in real use.
    """
    from countersign.auth import Role
    from countersign.auth.principals import bootstrap_admin, create_principal, issue_key

    admin = bootstrap_admin(db, name="admin-1")
    issued = {"admin": admin}
    for role in (Role.AGENT, Role.REVIEWER, Role.AUDITOR):
        p = create_principal(db, name=f"{role.value}-1", role=role, actor=admin.principal.name)
        issued[role.value] = issue_key(db, p.id, actor=admin.principal.name)
    return issued
