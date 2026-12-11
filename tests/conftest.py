import pytest

from countersign.config import CREDENTIAL_ENV_VARS


@pytest.fixture(autouse=True)
def _no_credentials(monkeypatch):
    """Run every test as if no credentials exist, whatever the shell exports.

    Settings reads the environment when it is built, so without this a
    developer with a real API key exported would get live network calls from
    the suite. Covers: M0-REQ-03a, ADR-0006
    """
    for name in CREDENTIAL_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
