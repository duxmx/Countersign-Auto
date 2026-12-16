"""Configuration, read from the environment, with defaults that need nothing.

Two namespaces, kept deliberately separate:

* ``COUNTERSIGN_*`` variables tune the system's own behaviour.
* Any other variable belongs to an external service (an LLM provider, a
  ticketing system, a mailbox). Setting one can switch a mock to a live
  connection, so every such variable is listed in ``CREDENTIAL_ENV_VARS``.
  The test suite clears that list before every test (ADR-0006), and a guard
  test fails if this module reads an external variable that is not listed.
* ``COUNTERSIGN_OIDC_*`` is both: it switches the dashboard to signing
  people in with Microsoft (M13), so it is listed as a credential too.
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
    # All three switch tickets from the mock to ServiceNow (M5).
    "SERVICENOW_INSTANCE_URL",
    "SERVICENOW_USERNAME",
    "SERVICENOW_PASSWORD",
    # All four switch mail from the mock to Microsoft Graph (M5).
    "GRAPH_TENANT_ID",
    "GRAPH_CLIENT_ID",
    "GRAPH_CLIENT_SECRET",
    "GRAPH_MAILBOX",
    # All three switch the dashboard from key sign-in to Microsoft (M13).
    "COUNTERSIGN_OIDC_TENANT_ID",
    "COUNTERSIGN_OIDC_CLIENT_ID",
    "COUNTERSIGN_OIDC_CLIENT_SECRET",
)

# Countersign's own secrets. They switch on no external service, so they are
# not credentials in the ADR-0006 sense, but the test suite clears them too:
# a key exported in a developer's shell must not change what a test sees.
SECRET_ENV_VARS: tuple[str, ...] = (
    "COUNTERSIGN_AGENT_API_KEY",
    "COUNTERSIGN_ASSISTANT_API_KEY",
    "COUNTERSIGN_ADMIN_API_KEY",
)

DEFAULT_LLM_MODEL = "claude-opus-5-5"
DEFAULT_ASSISTANT_MODEL = "claude-haiku-5-5"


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

    # Ticketing (M5). Unset means the mock; see connectors.registry.
    servicenow_instance_url: str | None = field(
        default_factory=lambda: os.getenv("SERVICENOW_INSTANCE_URL") or None
    )
    servicenow_username: str | None = field(
        default_factory=lambda: os.getenv("SERVICENOW_USERNAME") or None
    )
    servicenow_password: str | None = field(
        default_factory=lambda: os.getenv("SERVICENOW_PASSWORD") or None, repr=False
    )
    servicenow_table: str = field(
        default_factory=lambda: os.getenv("COUNTERSIGN_SERVICENOW_TABLE", "incident")
    )
    # Overrides of the urgency and impact each priority is filed with, such
    # as "high=1/2"; see connectors.servicenow.LEVELS.
    servicenow_priorities: str = field(
        default_factory=lambda: os.getenv("COUNTERSIGN_SERVICENOW_PRIORITIES", "")
    )

    # Mail (M5). Unset means the mock; see connectors.registry.
    graph_tenant_id: str | None = field(
        default_factory=lambda: os.getenv("GRAPH_TENANT_ID") or None
    )
    graph_client_id: str | None = field(
        default_factory=lambda: os.getenv("GRAPH_CLIENT_ID") or None
    )
    graph_client_secret: str | None = field(
        default_factory=lambda: os.getenv("GRAPH_CLIENT_SECRET") or None, repr=False
    )
    graph_mailbox: str | None = field(default_factory=lambda: os.getenv("GRAPH_MAILBOX") or None)

    # Single sign-on for people (M13). Unset means people sign in to the
    # dashboard with a key, the demo mode; see auth.oidc.oidc_config.
    oidc_tenant_id: str | None = field(
        default_factory=lambda: os.getenv("COUNTERSIGN_OIDC_TENANT_ID") or None
    )
    oidc_client_id: str | None = field(
        default_factory=lambda: os.getenv("COUNTERSIGN_OIDC_CLIENT_ID") or None
    )
    oidc_client_secret: str | None = field(
        default_factory=lambda: os.getenv("COUNTERSIGN_OIDC_CLIENT_SECRET") or None, repr=False
    )

    # The agent's own Countersign API key (M6). Not an external credential,
    # so not in CREDENTIAL_ENV_VARS, but a secret all the same.
    agent_api_key: str | None = field(
        default_factory=lambda: os.getenv("COUNTERSIGN_AGENT_API_KEY") or None, repr=False
    )
    # The key the MCP server serves a model under (M7): an agent-role
    # principal of its own, so the audit trail tells a model's actions apart.
    assistant_api_key: str | None = field(
        default_factory=lambda: os.getenv("COUNTERSIGN_ASSISTANT_API_KEY") or None, repr=False
    )
    # The model the model-driven assistant runs on (M16). The cheapest
    # current one unless set: its work is choosing among a few typed tools.
    assistant_model: str = field(
        default_factory=lambda: os.getenv("COUNTERSIGN_ASSISTANT_MODEL", DEFAULT_ASSISTANT_MODEL)
    )
    # The key the principal and key commands act under (M10). Read from the
    # environment, never an argument, which would leave it in shell history.
    admin_api_key: str | None = field(
        default_factory=lambda: os.getenv("COUNTERSIGN_ADMIN_API_KEY") or None, repr=False
    )

    def secret_values(self) -> list[str]:
        """The secrets that are set, for ``logs.configure_logging`` to strip
        from any line they slip into."""
        candidates = (
            self.anthropic_api_key,
            self.servicenow_password,
            self.graph_client_secret,
            self.oidc_client_secret,
            self.agent_api_key,
            self.assistant_api_key,
            self.admin_api_key,
        )
        return [value for value in candidates if value]


def get_settings() -> Settings:
    return Settings()
