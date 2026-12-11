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
CREDENTIAL_ENV_VARS: tuple[str, ...] = (
    # Switches extraction from rules to Claude (M3).
    "ANTHROPIC_API_KEY",
)

DEFAULT_LLM_MODEL = "claude-opus-5-5"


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
    llm_model: str = field(
        default_factory=lambda: os.getenv("COUNTERSIGN_LLM_MODEL", DEFAULT_LLM_MODEL)
    )
    # Left out of repr so a printed Settings never shows the key. Read only
    # from this variable: the SDK can also find a CLI login on disk, and that
    # must not switch on live calls by itself (M3-REQ-06b).
    anthropic_api_key: str | None = field(
        default_factory=lambda: os.getenv("ANTHROPIC_API_KEY") or None, repr=False
    )


def get_settings() -> Settings:
    return Settings()
