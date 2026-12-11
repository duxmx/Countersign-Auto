import pytest

from countersign.config import CREDENTIAL_ENV_VARS
from countersign.db import connect


@pytest.fixture(autouse=True)
def _no_credentials(monkeypatch):
    """Run every test as if no credentials exist, whatever the shell exports.

    Settings reads the environment when it is built, so without this a
    developer with a real API key exported would get live network calls from
    the suite. Covers: M0-REQ-03a, ADR-0006
    """
    for name in CREDENTIAL_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def db(tmp_path):
    """A fresh, migrated database file per test.

    A file rather than ``:memory:`` so WAL mode and multi-connection tests
    behave as they do in use, and in ``tmp_path`` so no test touches ``data/``.
    """
    conn = connect(tmp_path / "countersign.db")
    yield conn
    conn.close()
