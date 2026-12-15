"""Check the ServiceNow connector against a real instance.

The connector is tested only against ``tests/fakes/servicenow.py``, an
emulator written from ServiceNow's public documentation. This script runs it
against a real instance, such as a free developer instance, to find out
whether that reading of the documentation was right. It is a manual tool:
the test suite runs it only against the emulator, and that proves the
script, not the connector.

    .venv/Scripts/python scripts/servicenow_live_check.py

Credentials come from ``~/.countersign/servicenow.env`` (or ``--env-file``),
a file outside the repository with three lines::

    SERVICENOW_INSTANCE_URL=https://devNNNNNN.service-now.com
    SERVICENOW_USERNAME=admin
    SERVICENOW_PASSWORD=...

They are never taken as arguments, which would leave them in shell history,
and never printed: the instance number is masked in the output, and every
line is scrubbed of the password before it is written.

What it checks, in order, stopping at the first stage that fails:

1. **Sign-in.** The instance answers the Table API with the credentials.
2. **Connector.** An incident filed under a key unique to this run is read
   back field by field. The real Table API ignores a field it does not know
   where the emulator refuses it, so a misspelled field would pass the tests
   and be lost here. Filing again with the same key returns the same
   incident, and only one exists. Resolving it makes the connector read
   ``resolved``.
3. **Full run.** On a scratch database of synthetic data, deleted after: the
   agent plans a request, a reviewer approves the ticket, the agent files
   it, the script resolves it as a person in ServiceNow would, and the
   agent's next run closes the request.
4. **Wrong password.** A wrong password is refused, and the error does not
   repeat it. Run last, so an account lockout cannot affect the rest.

The script resolves incidents itself with ``PATCH`` (``state`` 6 with a
resolution code and notes, which a data policy requires), a call the
connector does not make. An integration user with only ``itil`` may be
unable to set the resolution code: one developer instance accepted the
write with HTTP 200 and kept the field empty. Rather than give that user
more rights than Countersign needs, run with ``--resolve-by-hand``: the
script names each incident and waits until a person resolves it in
ServiceNow, which is also how a ticket is finished in real use.

It leaves two resolved incidents behind, both marked as synthetic in their
short description.

Each scratch database has its own random id, which the full-run ticket's
key carries (``db.ticket_key``), so runs do not find each other's incidents.
Before filing, the script still checks that no incident carries the key,
since reusing one would pass the check without filing anything.
"""

from __future__ import annotations

import argparse
import random
import re
import sqlite3
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import quote, urlsplit

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from countersign import operations as ops  # noqa: E402
from countersign.agent.payloads import ActionKind  # noqa: E402
from countersign.agent.runner import Agent  # noqa: E402
from countersign.auth import Role  # noqa: E402
from countersign.auth.principals import bootstrap_admin  # noqa: E402
from countersign.config import Settings  # noqa: E402
from countersign.connectors import (  # noqa: E402
    ConnectorError,
    ConnectorRejected,
    ConnectorUnavailable,
    TicketStatus,
    TicketSystem,
    UnexpectedResponse,
)
from countersign.connectors.http import HttpService, Transport, make_client  # noqa: E402
from countersign.connectors.mock import MockMailbox  # noqa: E402
from countersign.connectors.models import InboundEmail, TicketDraft, TicketPriority  # noqa: E402
from countersign.connectors.registry import Connectors, build_connectors  # noqa: E402
from countersign.db import ActionStatus, DataError, connect, list_audit, ticket_key  # noqa: E402
from countersign.db.models import RequestStatus  # noqa: E402
from countersign.demo import load_samples  # noqa: E402
from countersign.extraction.heuristic import HeuristicExtractor  # noqa: E402

DEFAULT_ENV_FILE = Path.home() / ".countersign" / "servicenow.env"
REQUIRED = ("SERVICENOW_INSTANCE_URL", "SERVICENOW_USERNAME", "SERVICENOW_PASSWORD")
TABLE_PATH = "/api/now/table/incident"
RESOLVED = "6"
# Resolved or closed: what a person finishing a ticket by hand may choose.
FINISHED_STATES = frozenset({"6", "7"})
DEFAULT_CLOSE_CODE = "Solution provided"
# Fields read back after filing, to see what the instance kept.
STORED_FIELDS = (
    "sys_id,number,state,short_description,description,urgency,impact,priority,"
    "correlation_id,correlation_display,caller_id"
)
WAKE_HINT = (
    "a developer instance that is asleep answers with a wake-up page instead of JSON;"
    " wake it from developer.servicenow.com and run again"
)


class CheckFailed(Exception):
    """A check did not hold; the message says what was expected."""


class EnvFileError(Exception):
    """The credentials file is missing or incomplete."""


@dataclass(frozen=True)
class Credentials:
    instance_url: str
    username: str
    password: str


def read_env_file(path: Path) -> Credentials:
    """The three settings from ``path``, a ``KEY=VALUE`` file.

    Read as ``utf-8-sig`` because PowerShell's ``Out-File`` writes a byte
    order mark. Values may be quoted. Error messages name keys, never values.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise EnvFileError(f"no credentials file at {path}") from None
    values: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.removeprefix("export ").partition("=")
        if not sep:
            raise EnvFileError(f"{path}, line {number}: expected KEY=VALUE")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    missing = [key for key in REQUIRED if not values.get(key)]
    if missing:
        raise EnvFileError(f"{path} does not set {', '.join(missing)}")
    url = values["SERVICENOW_INSTANCE_URL"].rstrip("/")
    if urlsplit(url).scheme != "https":
        raise EnvFileError("SERVICENOW_INSTANCE_URL must start with https://")
    return Credentials(url, values["SERVICENOW_USERNAME"], values["SERVICENOW_PASSWORD"])


def masked_host(url: str) -> str:
    """The instance's host with its digits hidden, so output can be shared."""
    return re.sub(r"\d", "x", urlsplit(url).hostname or "?")


class Report:
    """Writes one line per check, with every secret scrubbed out."""

    def __init__(self, out: TextIO, secrets: Sequence[str]) -> None:
        self._out = out
        self._secrets = [s for s in secrets if s]
        self.failed = False

    def line(self, text: str) -> None:
        for secret in self._secrets:
            text = text.replace(secret, "[redacted]")
        self._out.write(text + "\n")
        self._out.flush()

    def ok(self, check: str, detail: str) -> None:
        self.line(f"ok    {check}: {detail}")

    def fail(self, check: str, detail: str) -> None:
        self.failed = True
        self.line(f"FAIL  {check}: {detail}")


class Instance:
    """The script's own Table API calls, through the same ``HttpService``
    and retry rule as the connector."""

    def __init__(self, http: HttpService) -> None:
        self._http = http

    def first_record(self) -> list[dict[str, Any]]:
        response = self._http.call(
            "check_sign_in",
            "GET",
            TABLE_PATH,
            changes_state=False,
            params={"sysparm_fields": "sys_id", "sysparm_limit": "1"},
        )
        return self._result_list(response, "check_sign_in")

    def by_key(self, key: str) -> list[dict[str, Any]]:
        response = self._http.call(
            "find_by_key",
            "GET",
            TABLE_PATH,
            changes_state=False,
            params={
                "sysparm_fields": "sys_id,number,state,correlation_id",
                "sysparm_query": f"correlation_id={key}",
                "sysparm_exclude_reference_link": "true",
            },
        )
        return self._result_list(response, "find_by_key")

    def stored(self, sys_id: str) -> dict[str, Any]:
        response = self._http.call(
            "read_stored",
            "GET",
            f"{TABLE_PATH}/{quote(sys_id, safe='')}",
            changes_state=False,
            params={"sysparm_fields": STORED_FIELDS, "sysparm_exclude_reference_link": "true"},
        )
        return self._result_one(response, "read_stored")

    def users(self, query: str) -> list[str]:
        """The sys_ids of the users matching ``query``, at most two."""
        response = self._http.call(
            "find_users",
            "GET",
            "/api/now/table/sys_user",
            changes_state=False,
            params={"sysparm_query": query, "sysparm_fields": "sys_id", "sysparm_limit": "2"},
        )
        return [str(r.get("sys_id")) for r in self._result_list(response, "find_users")]

    def update(self, sys_id: str, fields: dict[str, str], operation: str) -> dict[str, Any]:
        response = self._http.call(
            operation,
            "PATCH",
            f"{TABLE_PATH}/{quote(sys_id, safe='')}",
            changes_state=True,
            params={"sysparm_fields": "sys_id,number,state,correlation_id"},
            json=fields,
        )
        return self._result_one(response, operation)

    def _result_list(self, response: Any, operation: str) -> list[dict[str, Any]]:
        body = self._http.json(response, operation)
        result = body.get("result") if isinstance(body, dict) else None
        if not isinstance(result, list):
            raise CheckFailed(f"{operation}: expected a list under 'result'")
        return result

    def _result_one(self, response: Any, operation: str) -> dict[str, Any]:
        body = self._http.json(response, operation)
        result = body.get("result") if isinstance(body, dict) else None
        if not isinstance(result, dict):
            raise CheckFailed(f"{operation}: expected a record under 'result'")
        return result


@dataclass
class Wiring:
    """How the script reaches the instance. Tests pass an emulator's
    transport and a sleep that does not wait."""

    transport: Transport | None = None
    sleep: Callable[[float], None] = time.sleep
    rand: Callable[[], float] = random.random

    def http(self, creds: Credentials, password: str | None = None) -> HttpService:
        client = make_client(
            base_url=creds.instance_url,
            auth=(creds.username, creds.password if password is None else password),
            transport=self.transport,
        )
        return HttpService("servicenow", client, sleep=self.sleep, rand=self.rand)

    def tickets(self, creds: Credentials) -> TicketSystem:
        """The connector exactly as Countersign builds it from settings."""
        settings = Settings(
            servicenow_instance_url=creds.instance_url,
            servicenow_username=creds.username,
            servicenow_password=creds.password,
            servicenow_table="incident",
            servicenow_priorities="",  # the defaults, which the field check expects
        )
        built = build_connectors(
            settings, transport=self.transport, sleep=self.sleep, rand=self.rand
        )
        return built.tickets


Resolve = Callable[[str, str, str], None]
"""Finish an incident: ``(sys_id, number, operation)``."""


@dataclass
class ResolveByApi:
    instance: Instance
    close_code: str

    def __call__(self, sys_id: str, number: str, operation: str) -> None:
        self.instance.update(
            sys_id,
            {
                "state": RESOLVED,
                "close_code": self.close_code,
                "close_notes": "Resolved by the Countersign live check. Synthetic data.",
            },
            operation,
        )


@dataclass
class ResolveByHand:
    """Ask a person to resolve the incident, and wait until they have."""

    instance: Instance
    report: Report
    sleep: Callable[[float], None]
    poll_seconds: float = 10.0
    wait_seconds: float = 900.0

    def __call__(self, sys_id: str, number: str, operation: str) -> None:
        minutes = round(self.wait_seconds / 60)
        self.report.line(
            f"todo  resolve {number} in ServiceNow now (State: Resolved, any resolution code"
            f" and notes); waiting up to {minutes} minutes"
        )
        unreachable = False
        for _ in range(int(self.wait_seconds // self.poll_seconds)):
            self.sleep(self.poll_seconds)
            # A wait of minutes outlasts a dropped connection or a laptop
            # asleep; the next poll tries again instead of ending the run.
            try:
                state = self.instance.stored(sys_id).get("state")
            except ConnectorUnavailable:
                if not unreachable:
                    self.report.line("wait  the instance did not answer; still waiting")
                unreachable = True
                continue
            unreachable = False
            if state in FINISHED_STATES:
                return
        raise CheckFailed(f"{number} was not resolved within {minutes} minutes")


def check_sign_in(report: Report, instance: Instance, creds: Credentials) -> None:
    instance.first_record()
    report.ok("sign-in", f"{masked_host(creds.instance_url)} answered the Table API")


def check_connector(
    report: Report,
    instance: Instance,
    tickets: TicketSystem,
    run_id: str,
    resolve: Resolve,
) -> None:
    key = f"countersign-livecheck-{run_id}"
    draft = TicketDraft(
        idempotency_key=key,
        summary=f"Countersign live check {run_id} (synthetic, safe to delete)",
        description="Filed by scripts/servicenow_live_check.py. Synthetic data, no real vendor.",
        priority=TicketPriority.LOW,
    )
    first = tickets.create_ticket(draft)
    if first.status is not TicketStatus.NEW:
        raise CheckFailed(f"a new incident read as {first.status.value}, expected new")
    report.ok("file", f"{first.number} filed, read as new")

    stored = instance.stored(first.id)
    sent = {
        "short_description": draft.summary,
        "description": draft.description,
        "urgency": "3",
        "impact": "3",
        "correlation_id": key,
        "correlation_display": "countersign",
    }
    lost = [name for name, value in sent.items() if str(stored.get(name, "")) != value]
    if lost:
        raise CheckFailed(f"the instance did not keep: {', '.join(lost)}")
    if not stored.get("caller_id"):
        raise CheckFailed("no caller was set, so a person cannot resolve it in the form")
    priority = stored.get("priority") or "not set"
    report.ok(
        "fields",
        f"all {len(sent)} fields kept, and a caller set; priority set by the instance: {priority}",
    )

    again = tickets.create_ticket(draft)
    found = instance.by_key(key)
    if again.id != first.id or len(found) != 1:
        raise CheckFailed(
            f"filing again gave {again.number}, and {len(found)} incidents carry the key;"
            f" expected {first.number} and 1"
        )
    report.ok("idempotency", f"filing again returned {first.number}; one incident carries the key")

    resolve(first.id, first.number, "resolve_check_incident")
    status = tickets.get_ticket(first.id).status
    if status not in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
        raise CheckFailed(f"after resolving, the connector read {status.value}")
    report.ok("read state", f"{first.number} finished; the connector read {status.value}")


def check_full_run(
    report: Report,
    instance: Instance,
    wiring: Wiring,
    creds: Credentials,
    run_id: str,
    resolve: Resolve,
) -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        conn = connect(Path(scratch) / "live-check.db")
        try:
            _full_run(
                report, instance, conn, wiring.tickets(creds), run_id, resolve, creds.username
            )
        finally:
            conn.close()


def _full_run(
    report: Report,
    instance: Instance,
    conn: sqlite3.Connection,
    tickets: TicketSystem,
    run_id: str,
    resolve: Resolve,
    username: str,
) -> None:
    admin = bootstrap_admin(conn, name="live-check-admin").principal
    agent = ops.create_principal(conn, admin, name="live-check-agent", role=Role.AGENT)
    reviewer = ops.create_principal(conn, admin, name="live-check-reviewer", role=Role.REVIEWER)

    sample = load_samples()[0]["email"]
    email = InboundEmail(
        **{**sample, "message_id": f"<live-check-{run_id}@countersign.invalid>"},
        received_at=datetime.now(UTC),
    )
    connectors = Connectors(mailbox=MockMailbox([email]), tickets=tickets)
    runner = Agent(conn, agent, connectors, HeuristicExtractor())

    first = runner.run_once()
    if len(first.planned) != 1 or first.problems:
        raise CheckFailed(f"planning: {first.problems or 'nothing planned'}")
    (request_id,) = first.planned
    detail = ops.view_request(conn, reviewer, request_id)
    (action,) = [a for a in detail.actions if a.kind == ActionKind.CREATE_TICKET.value]
    key = ticket_key(conn, action.id)
    stale = instance.by_key(key)
    if stale:
        numbers = ", ".join(str(r.get("number")) for r in stale)
        raise CheckFailed(
            f"{numbers} already carries the key {key}, so the agent would reuse it instead of"
            " filing. A run that stopped early left it: change its correlation_id or delete it,"
            " then run again"
        )
    report.ok("plan", f"request {request_id} planned; ticket proposal {action.id} pending")

    ops.decide(
        conn, reviewer, action.id, expected_version=action.version, decision=ActionStatus.APPROVED
    )
    # The check is of ticketing: the questionnaire email is rejected, so
    # nothing is left in flight when the ticket is resolved (ADR-0019).
    for other in detail.actions:
        if other.id != action.id:
            ops.decide(
                conn,
                reviewer,
                other.id,
                expected_version=other.version,
                decision=ActionStatus.REJECTED,
                note="live check: ticketing only",
            )
    second = runner.run_once()
    filed = ops.view_action(conn, reviewer, action.id)
    if filed.status is not ActionStatus.EXECUTED or second.problems:
        raise CheckFailed(f"executing: status {filed.status.value}, {second.problems}")
    number, sys_id = filed.result["ticket_number"], filed.result["ticket_id"]
    matches = instance.by_key(key)
    if [r.get("sys_id") for r in matches] != [sys_id]:
        raise CheckFailed(f"{len(matches)} incidents carry {key}, expected only {number}")
    report.ok("execute", f"approved by the reviewer, filed by the agent as {number}")
    report.ok("caller", _check_caller(instance, sys_id, number, email.sender, username))

    resolve(sys_id, number, "resolve_run_incident")
    third = runner.run_once()
    request = ops.view_request(conn, reviewer, request_id).request
    if request.status is not RequestStatus.CLOSED or third.problems:
        raise CheckFailed(f"tracking: request is {request.status.value}, {third.problems}")
    closing = list_audit(conn, entity_type="request", entity_id=request_id)[-1]
    report.ok(
        "track",
        f"{number} resolved in ServiceNow; the agent closed request {request_id}"
        f" (audit: ticket {closing.detail.get('ticket')}, {closing.detail.get('ticket_status')})",
    )


def _check_caller(
    instance: Instance, sys_id: str, number: str, requester: str, username: str
) -> str:
    """Whether the incident's caller is the one the connector should choose:
    the requester if exactly one active user has their address, else the
    integration user. Says which, since only the first proves the match."""
    caller = instance.stored(sys_id).get("caller_id")
    people = instance.users(f"email={requester}^active=true")
    if len(people) == 1:
        if caller != people[0]:
            raise CheckFailed(f"{number}'s caller is not the requester, who is a user here")
        return f"{number}'s caller is the requester, matched by email"
    own = instance.users(f"user_name={username}")
    if [caller] != own:
        raise CheckFailed(f"{number}'s caller is not the integration user")
    return (
        f"{number}'s caller is the integration user; the requester is not one active user here,"
        " so matching by email was not exercised"
    )


def check_wrong_password(report: Report, wiring: Wiring, creds: Credentials) -> None:
    wrong = f"not-the-password-{uuid.uuid4().hex}"
    try:
        Instance(wiring.http(creds, password=wrong)).first_record()
    except ConnectorRejected as exc:
        message = str(exc)
        if exc.status != 401:
            raise CheckFailed(f"expected HTTP 401, got {exc.status}: {message}") from exc
        if wrong in message or creds.password in message:
            raise CheckFailed("the error repeats a password") from exc
        report.ok("wrong password", f"refused with HTTP 401 ({message})")
        return
    raise CheckFailed("the instance accepted a wrong password")


def run(
    env_file: Path,
    out: TextIO,
    *,
    wiring: Wiring | None = None,
    close_code: str = DEFAULT_CLOSE_CODE,
    by_hand: bool = False,
) -> int:
    """0 if every check held, 1 if one failed, 2 if it could not start."""
    wiring = wiring or Wiring()
    try:
        creds = read_env_file(env_file)
    except EnvFileError as exc:
        out.write(f"error: {exc}\n")
        return 2
    report = Report(out, [creds.password])
    instance = Instance(wiring.http(creds))
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    report.line(f"Countersign ServiceNow live check, run {run_id}")
    resolve: Resolve = (
        ResolveByHand(instance, report, wiring.sleep)
        if by_hand
        else ResolveByApi(instance, close_code)
    )

    stages: list[tuple[str, Callable[[], None]]] = [
        ("sign-in", lambda: check_sign_in(report, instance, creds)),
        (
            "connector",
            lambda: check_connector(report, instance, wiring.tickets(creds), run_id, resolve),
        ),
        (
            "full run",
            lambda: check_full_run(report, instance, wiring, creds, run_id, resolve),
        ),
        ("wrong password", lambda: check_wrong_password(report, wiring, creds)),
    ]
    for name, stage in stages:
        try:
            stage()
        except CheckFailed as exc:
            report.fail(name, str(exc))
        except UnexpectedResponse as exc:
            report.fail(name, f"{exc}; {WAKE_HINT}")
        except ConnectorRejected as exc:
            hint = {
                401: "; check the username and password",
                403: "; if this user may not resolve incidents, run with --resolve-by-hand",
            }.get(exc.status, "")
            report.fail(name, f"{exc}{hint}")
        except (ConnectorError, DataError) as exc:
            report.fail(name, str(exc))
        if report.failed:
            report.line("Stopped. Nothing after this stage ran.")
            return 1
    report.line("Every check held.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    parser.add_argument(
        "--close-code",
        default=DEFAULT_CLOSE_CODE,
        help="resolution code for resolving incidents; older releases use other names",
    )
    parser.add_argument(
        "--resolve-by-hand",
        action="store_true",
        help="wait for a person to resolve each incident in ServiceNow instead of doing it",
    )
    args = parser.parse_args(argv)
    return run(args.env_file, sys.stdout, close_code=args.close_code, by_hand=args.resolve_by_hand)


if __name__ == "__main__":
    sys.exit(main())
