"""Choose each connector from the configuration (M5-REQ-02, ADR-0006).

Per service: no variables set, the mock; every variable set, the live
connector; some set, a ``ConfigurationError`` naming the missing ones. A
half-configured service never falls back to the mock, because that would let
someone believe tickets are being opened when they are not.

Building a live connector opens no connection; the first call does.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass

from countersign.config import Settings
from countersign.connectors.base import Mailbox, TicketSystem
from countersign.connectors.graph import AppToken, GraphMailbox
from countersign.connectors.http import HttpService, Transport, make_client
from countersign.connectors.mock import MockMailbox, MockTicketSystem
from countersign.connectors.servicenow import ServiceNowTicketSystem, parse_levels

log = logging.getLogger(__name__)

# Environment variable -> Settings attribute, per service.
SERVICENOW_VARS = {
    "SERVICENOW_INSTANCE_URL": "servicenow_instance_url",
    "SERVICENOW_USERNAME": "servicenow_username",
    "SERVICENOW_PASSWORD": "servicenow_password",
}
GRAPH_VARS = {
    "GRAPH_TENANT_ID": "graph_tenant_id",
    "GRAPH_CLIENT_ID": "graph_client_id",
    "GRAPH_CLIENT_SECRET": "graph_client_secret",
    "GRAPH_MAILBOX": "graph_mailbox",
}


class ConfigurationError(Exception):
    """The configuration cannot be used as it stands. The message names
    variables, never their values."""


@dataclass(frozen=True)
class Connectors:
    mailbox: Mailbox
    tickets: TicketSystem


def build_connectors(
    settings: Settings,
    *,
    transport: Transport | None = None,
    sleep: Callable[[float], None] = time.sleep,
    rand: Callable[[], float] = random.random,
) -> Connectors:
    """The connectors the configuration asks for.

    ``transport``, ``sleep`` and ``rand`` exist for tests, which wire the
    live connectors to emulators; production code leaves them alone.
    """

    def http(
        service: str, *, base_url: str = "", auth: tuple[str, str] | None = None
    ) -> HttpService:
        client = make_client(base_url=base_url, auth=auth, transport=transport)
        return HttpService(service, client, sleep=sleep, rand=rand)

    tickets: TicketSystem
    if _is_configured("ServiceNow", settings, SERVICENOW_VARS):
        url = (settings.servicenow_instance_url or "").rstrip("/")
        if not url.startswith("https://"):
            raise ConfigurationError(
                "SERVICENOW_INSTANCE_URL must start with https://, so the password "
                "is never sent in clear text"
            )
        try:
            levels = parse_levels(settings.servicenow_priorities)
        except ValueError as exc:
            raise ConfigurationError(f"COUNTERSIGN_SERVICENOW_PRIORITIES: {exc}") from None
        tickets = ServiceNowTicketSystem(
            http(
                "servicenow",
                base_url=url,
                auth=(settings.servicenow_username or "", settings.servicenow_password or ""),
            ),
            table=settings.servicenow_table,
            username=settings.servicenow_username,
            levels=levels,
        )
    else:
        tickets = MockTicketSystem()

    mailbox: Mailbox
    if _is_configured("Microsoft Graph", settings, GRAPH_VARS):
        graph = http("graph")
        mailbox = GraphMailbox(
            graph,
            token=AppToken(
                graph,
                tenant_id=settings.graph_tenant_id or "",
                client_id=settings.graph_client_id or "",
                client_secret=settings.graph_client_secret or "",
            ),
            mailbox=settings.graph_mailbox or "",
        )
    else:
        mailbox = MockMailbox()

    log.info("connectors selected", extra={"mail": mailbox.service, "tickets": tickets.service})
    return Connectors(mailbox=mailbox, tickets=tickets)


def _is_configured(service: str, settings: Settings, variables: dict[str, str]) -> bool:
    missing = [name for name, attr in variables.items() if not getattr(settings, attr)]
    if not missing:
        return True
    if len(missing) == len(variables):
        return False
    raise ConfigurationError(
        f"{service} is partly configured; also set {', '.join(missing)}, "
        "or unset the rest to use the mock"
    )
