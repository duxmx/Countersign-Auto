"""Configuration, read from the environment, with defaults that need nothing.

Two namespaces, kept deliberately separate:

* ``COUNTERSIGN_*`` variables tune the system's own behaviour.
* Any other variable belongs to an external service (an LLM provider, a
  ticketing system, a mailbox). Setting one can switch a mock to a live
  connection, so every such variable is listed in ``CREDENTIAL_ENV_VARS``.
  The test suite clears that list before every test (ADR-0006), and a guard
  test fails if this module reads an external variable that is not listed.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# Each live integration adds its variables here in the commit that adds it.
CREDENTIAL_ENV_VARS: tuple[str, ...] = ()


@dataclass(frozen=True)
class Settings:
    """Runtime settings. Every field has a default, so the system starts with
    an empty environment and no credentials at all."""

    db_path: Path = field(
        default_factory=lambda: Path(
            os.getenv("COUNTERSIGN_DB", str(REPO_ROOT / "data" / "countersign.db"))
        )
    )
    log_level: str = field(default_factory=lambda: os.getenv("COUNTERSIGN_LOG_LEVEL", "INFO"))


def get_settings() -> Settings:
    return Settings()
