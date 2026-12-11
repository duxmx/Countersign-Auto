"""Configuration needs nothing to start, and tests never see real credentials."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from countersign import config
from countersign.config import CREDENTIAL_ENV_VARS, Settings


def test_settings_need_no_credentials(monkeypatch):
    """Covers: M0-REQ-02, ADR-0006"""
    for name in list(os.environ):
        if name.startswith("COUNTERSIGN_"):
            monkeypatch.delenv(name)

    s = Settings()

    assert s.db_path.name == "countersign.db"
    assert s.log_level == "INFO"


def test_behaviour_settings_come_from_the_environment(monkeypatch, tmp_path):
    """Covers: M0-REQ-02a"""
    monkeypatch.setenv("COUNTERSIGN_DB", str(tmp_path / "x.db"))
    monkeypatch.setenv("COUNTERSIGN_LOG_LEVEL", "DEBUG")

    s = Settings()

    assert s.db_path == tmp_path / "x.db"
    assert s.log_level == "DEBUG"


@pytest.mark.parametrize("name", CREDENTIAL_ENV_VARS)
def test_exported_credentials_are_ignored(name):
    """The autouse fixture has already run, so a credential exported in the
    shell must be invisible here. Parametrised over the credential list, so
    each integration's variables are checked as they are added.

    Covers: M0-REQ-03a
    """
    assert name not in os.environ


def test_every_external_variable_read_by_config_is_a_listed_credential():
    """Guard: config reads COUNTERSIGN_* for its own behaviour. Any other
    variable belongs to an external service and must be in
    CREDENTIAL_ENV_VARS, or the suite could reach a live system.

    Covers: M0-REQ-03b, ADR-0006
    """
    source = Path(config.__file__).read_text(encoding="utf-8")
    read = set(re.findall(r'getenv\(\s*"([A-Z0-9_]+)"', source))

    assert read, "the pattern found no variables; the guard itself is broken"
    external = {n for n in read if not n.startswith("COUNTERSIGN_")}
    assert external <= set(CREDENTIAL_ENV_VARS), sorted(external - set(CREDENTIAL_ENV_VARS))
