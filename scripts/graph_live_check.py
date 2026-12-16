"""Check the Graph connector against a real mailbox, through a person's sign-in.

The connector is tested only against ``tests/fakes/graph.py``, an emulator
written from Microsoft's public documentation. Countersign reaches mail as
an app with its own identity, which needs an organisation's Microsoft 365
tenant and an administrator's consent. Without one, this script reaches a
real mailbox the other way Graph allows: a person signs in to a personal
Outlook.com account, and the connector reads and sends as them (``/me``).

What that tests, and what it does not:

* **Tested live:** listing the inbox with the connector's ``$filter``,
  ``$orderby``, ``$select`` and ``$top``; following ``@odata.nextLink``;
  parsing real messages; ``sendMail``; and the agent's whole loop over
  them. These are the same calls whichever identity makes them.
* **Not tested:** the app's own token (``AppToken``, the client-credentials
  grant), the application permissions an administrator grants, and a
  shared mailbox. Those stay as written from the documentation.

    .venv/Scripts/python scripts/graph_live_check.py

Settings come from ``~/.countersign/graph.env`` (or ``--env-file``), a file
outside the repository::

    GRAPH_CLIENT_ID=<the app registration's Application (client) ID>
    # optional: common, if the app also allows work accounts
    GRAPH_AUTHORITY=consumers

The app is registered as a public client, so there is no secret. The person
signs in in a browser with the code the script prints; the script never sees
their password. The access token, the client ID and the mailbox's address
are scrubbed from every line of output.

What it checks, in order, stopping at the first stage that fails:

1. **Sign-in.** The device authorization grant gives a token for
   ``Mail.Read``, ``Mail.Send`` and ``User.Read``.
2. **Read.** The whole inbox, one message per page, so paging is real.
   Every message is read; none is rejected. An empty inbox stops the run.
3. **Since.** Reading from the newest message's time returns it, and
   nothing older: the filter Countersign polls with.
4. **Send.** A synthetic request, sent by the connector to the mailbox
   itself, arrives with its subject, body and sender intact.
5. **Full run.** On a scratch database, deleted after: the agent polls the
   live inbox and plans every request; polling again stores nothing twice;
   a reviewer approves only the questionnaire for the script's own request
   (every other proposal is rejected, so nothing is sent to anyone else);
   the agent sends it through Graph, and it arrives. Tickets go to the mock.
6. **Bad token.** A made-up token is refused with HTTP 401, and the error
   does not repeat it.

It leaves two messages in the mailbox, its request and the questionnaire,
both marked as synthetic.
"""

from __future__ import annotations

import argparse
import random
import sqlite3
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import quote

import httpx2

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from countersign import operations as ops  # noqa: E402
from countersign.agent.payloads import ActionKind  # noqa: E402
from countersign.agent.runner import Agent  # noqa: E402
from countersign.auth import Role  # noqa: E402
from countersign.auth.principals import bootstrap_admin  # noqa: E402
from countersign.connectors import (  # noqa: E402
    ConnectorError,
    ConnectorRejected,
    InboundEmail,
    OutboundEmail,
)
from countersign.connectors.graph import GRAPH, LOGIN, GraphMailbox  # noqa: E402
from countersign.connectors.http import HttpService, Transport, make_client  # noqa: E402
from countersign.connectors.mock import MockTicketSystem  # noqa: E402
from countersign.connectors.registry import Connectors  # noqa: E402
from countersign.db import ActionStatus, DataError, connect  # noqa: E402
from countersign.demo import load_samples  # noqa: E402
from countersign.extraction.heuristic import HeuristicExtractor  # noqa: E402

DEFAULT_ENV_FILE = Path.home() / ".countersign" / "graph.env"
SCOPES = " ".join(
    f"https://graph.microsoft.com/{name}" for name in ("Mail.Read", "Mail.Send", "User.Read")
)
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
# How long to wait for a sent message to arrive, and how often to look.
ARRIVAL_WAIT_S = 180.0
ARRIVAL_POLL_S = 10.0


class CheckFailed(Exception):
    """A check did not hold; the message says what was expected."""


class EnvFileError(Exception):
    """The settings file is missing or incomplete."""


@dataclass(frozen=True)
class Settings:
    client_id: str
    authority: str = "consumers"


def read_env_file(path: Path) -> Settings:
    """``GRAPH_CLIENT_ID`` and the optional ``GRAPH_AUTHORITY`` from
    ``path``. Read as ``utf-8-sig`` because PowerShell writes a byte order
    mark. Error messages name keys, never values."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise EnvFileError(f"no settings file at {path}") from None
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
    if not values.get("GRAPH_CLIENT_ID"):
        raise EnvFileError(f"{path} does not set GRAPH_CLIENT_ID")
    authority = values.get("GRAPH_AUTHORITY") or "consumers"
    if authority not in ("consumers", "common"):
        raise EnvFileError("GRAPH_AUTHORITY must be consumers or common")
    return Settings(values["GRAPH_CLIENT_ID"], authority)


class Report:
    """Writes one line per check, with every secret scrubbed out. Secrets
    learned during the run (the token, the address) are added as they come."""

    def __init__(self, out: TextIO, secrets: Sequence[str] = ()) -> None:
        self._out = out
        self._secrets: dict[str, str] = {}
        for secret in secrets:
            self.hide(secret, "[redacted]")
        self.failed = False

    def hide(self, secret: str, label: str) -> None:
        if secret:
            self._secrets[secret] = label

    def line(self, text: str) -> None:
        for secret, label in self._secrets.items():
            text = text.replace(secret, label)
        self._out.write(text + "\n")
        self._out.flush()

    def ok(self, check: str, detail: str) -> None:
        self.line(f"ok    {check}: {detail}")

    def fail(self, check: str, detail: str) -> None:
        self.failed = True
        self.line(f"FAIL  {check}: {detail}")


@dataclass
class Wiring:
    """How the script reaches Microsoft. Tests pass an emulator's transport
    and a sleep that does not wait."""

    transport: Transport | None = None
    sleep: Callable[[float], None] = time.sleep
    rand: Callable[[], float] = random.random
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    def client(self) -> httpx2.Client:
        return make_client(transport=self.transport)

    def http(self) -> HttpService:
        return HttpService("graph", self.client(), sleep=self.sleep, rand=self.rand)

    def mailbox(self, token: str, *, page_size: int = 50) -> GraphMailbox:
        return GraphMailbox(self.http(), token=lambda: token, mailbox=None, page_size=page_size)


def sign_in(report: Report, wiring: Wiring, settings: Settings) -> str:
    """A person's access token, by the device authorization grant.

    These calls are the script's, not the connector's, and are made
    directly: the polling depends on the error code (``authorization_pending``),
    which the connector's error handling reduces to a message.
    """
    base = f"{LOGIN}/{quote(settings.authority, safe='')}/oauth2/v2.0"
    client = wiring.client()
    started = client.post(
        f"{base}/devicecode", data={"client_id": settings.client_id, "scope": SCOPES}
    )
    grant = _json(started)
    if started.status_code != 200 or "device_code" not in grant:
        raise CheckFailed(f"could not start the sign-in: {_oauth_error(grant, started)}")
    report.line(
        f"todo  sign in now: open {grant.get('verification_uri')} and enter the code"
        f" {grant.get('user_code')}, as the test account; waiting up to"
        f" {round(int(grant.get('expires_in', 900)) / 60)} minutes"
    )
    interval = float(grant.get("interval", 5))
    deadline = float(grant.get("expires_in", 900))
    waited = 0.0
    while waited < deadline:
        wiring.sleep(interval)
        waited += interval
        polled = client.post(
            f"{base}/token",
            data={
                "grant_type": DEVICE_GRANT,
                "client_id": settings.client_id,
                "device_code": grant["device_code"],
            },
        )
        body = _json(polled)
        if polled.status_code == 200 and body.get("access_token"):
            token = str(body["access_token"])
            report.hide(token, "[token]")
            granted = set(str(body.get("scope", "")).split())
            missing = {"Mail.Read", "Mail.Send"} - {s.rsplit("/", 1)[-1] for s in granted}
            if missing:
                raise CheckFailed(
                    f"signed in, but the token lacks {', '.join(sorted(missing))};"
                    " add the delegated permissions to the app registration"
                )
            return token
        error = body.get("error")
        if error == "authorization_pending":
            continue
        if error == "slow_down":
            interval += 5
            continue
        raise CheckFailed(f"sign-in ended: {_oauth_error(body, polled)}")
    raise CheckFailed("nobody signed in before the code expired")


def _json(response: httpx2.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _oauth_error(body: dict[str, Any], response: httpx2.Response) -> str:
    code = body.get("error") or f"HTTP {response.status_code}"
    description = str(body.get("error_description") or "").split("\r\n")[0]
    return f"{code}: {description}" if description else str(code)


def own_address(report: Report, wiring: Wiring, token: str) -> str:
    """The signed-in mailbox's address, hidden from the output from here on."""
    http = wiring.http()
    response = http.call(
        "read_me",
        "GET",
        f"{GRAPH}/me",
        changes_state=False,
        params={"$select": "mail,userPrincipalName"},
        headers={"Authorization": f"Bearer {token}"},
    )
    me = http.json(response, "read_me")
    address = str((me or {}).get("mail") or (me or {}).get("userPrincipalName") or "")
    if "@" not in address:
        raise CheckFailed("Graph did not say the signed-in account's address")
    report.hide(address, "[the test mailbox]")
    report.hide(address.casefold(), "[the test mailbox]")
    return address


def check_read(report: Report, wiring: Wiring, token: str) -> list[InboundEmail]:
    batch = wiring.mailbox(token, page_size=1).fetch_since(None)
    if batch.rejected:
        reasons = "; ".join(f"{r.source_id}: {r.reason}" for r in batch.rejected)
        raise CheckFailed(f"{len(batch.rejected)} message(s) could not be read: {reasons}")
    if not batch.emails:
        raise CheckFailed("the inbox is empty; send the test emails first (check Junk too)")
    times = [e.received_at for e in batch.emails]
    if times != sorted(times):
        raise CheckFailed("messages did not come oldest first")
    whole = wiring.mailbox(token).fetch_since(None)
    if [e.message_id for e in whole.emails] != [e.message_id for e in batch.emails]:
        raise CheckFailed(
            f"one per page gave {len(batch.emails)} message(s), one page gave"
            f" {len(whole.emails)}: the page links were not followed to the end"
        )
    pages = "one page" if len(batch.emails) == 1 else f"{len(batch.emails)} pages of one"
    report.ok(
        "read",
        f"{len(batch.emails)} message(s) read in {pages}, the same as in one page;"
        " none rejected, oldest first",
    )
    return list(batch.emails)


def check_since(report: Report, wiring: Wiring, token: str, emails: list[InboundEmail]) -> None:
    newest = emails[-1]
    batch = wiring.mailbox(token).fetch_since(newest.received_at)
    ids = {e.message_id for e in batch.emails}
    if newest.message_id not in ids:
        raise CheckFailed("reading from the newest message's time did not return it")
    stamp = newest.received_at.replace(microsecond=0)
    older = [e for e in batch.emails if e.received_at < stamp]
    if older:
        raise CheckFailed(f"reading from the newest message's time returned {len(older)} older")
    report.ok("since", f"from the newest time: {len(ids)} message(s), the newest included")


def wait_for(
    wiring: Wiring, token: str, since: datetime, match: Callable[[InboundEmail], bool]
) -> InboundEmail | None:
    box = wiring.mailbox(token)
    waited = 0.0
    while waited <= ARRIVAL_WAIT_S:
        for email in box.fetch_since(since).emails:
            if match(email):
                return email
        wiring.sleep(ARRIVAL_POLL_S)
        waited += ARRIVAL_POLL_S
    return None


def check_send(
    report: Report, wiring: Wiring, token: str, address: str, run_id: str
) -> InboundEmail:
    sample = load_samples()[0]["email"]
    subject = f"{sample['subject']} [Countersign live check {run_id}, synthetic]"
    body = f"{sample['body']}\n\nSynthetic request sent by scripts/graph_live_check.py, {run_id}."
    before = wiring.now() - timedelta(minutes=2)
    wiring.mailbox(token).send(OutboundEmail(to=(address,), subject=subject, body=body))
    arrived = wait_for(wiring, token, before, lambda e: e.subject == subject)
    if arrived is None:
        raise CheckFailed(
            f"the message sent to the mailbox did not arrive in {ARRIVAL_WAIT_S:.0f}s"
        )
    if arrived.sender.casefold() != address.casefold():
        raise CheckFailed("the message arrived from another sender")
    if run_id not in arrived.body:
        raise CheckFailed("the message arrived without its body")
    report.ok("send", "a synthetic request sent to the mailbox arrived, subject and body intact")
    return arrived


def check_full_run(
    report: Report, wiring: Wiring, token: str, own: InboundEmail, address: str
) -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        conn = connect(Path(scratch) / "graph-live-check.db")
        try:
            _full_run(report, wiring, token, own, address, conn)
        finally:
            conn.close()


def _full_run(
    report: Report,
    wiring: Wiring,
    token: str,
    own: InboundEmail,
    address: str,
    conn: sqlite3.Connection,
) -> None:
    admin = bootstrap_admin(conn, name="live-check-admin").principal
    agent = ops.create_principal(conn, admin, name="live-check-agent", role=Role.AGENT)
    reviewer = ops.create_principal(conn, admin, name="live-check-reviewer", role=Role.REVIEWER)
    connectors = Connectors(mailbox=wiring.mailbox(token), tickets=MockTicketSystem())
    runner = Agent(conn, agent, connectors, HeuristicExtractor())

    first = runner.run_once()
    if first.problems or first.polled is None:
        raise CheckFailed(f"first run: {first.problems}")
    if first.polled.rejected:
        raise CheckFailed(f"first run: {len(first.polled.rejected)} message(s) rejected")
    stored = len(first.polled.new)
    mine = [
        r
        for r in (ops.view_request(conn, reviewer, i).request for i in first.polled.new)
        if r.source_message_id == own.message_id
    ]
    if len(mine) != 1:
        raise CheckFailed("the script's own request was not stored exactly once")
    (request,) = mine
    report.ok("poll", f"the agent stored {stored} request(s) and planned {len(first.planned)}")

    again = runner.run_once()
    if again.polled is None or again.polled.repeats < 1:
        raise CheckFailed("polling again did not see the newest message, which it should skip")
    report.ok(
        "idempotency",
        f"polling again: {again.polled.repeats} already stored, skipped;"
        f" {len(again.polled.new)} new",
    )

    target = None
    for action in ops.view_actions(conn, reviewer, status=ActionStatus.PENDING, limit=1000):
        if action.request_id == request.id and action.kind == ActionKind.SEND_EMAIL.value:
            target = action
            continue
        ops.decide(
            conn,
            reviewer,
            action.id,
            expected_version=action.version,
            decision=ActionStatus.REJECTED,
            note="live check: only the script's own request is answered",
        )
    if target is None:
        raise CheckFailed("no questionnaire was proposed for the script's own request")
    if [a.casefold() for a in target.payload.get("to", [])] != [address.casefold()]:
        raise CheckFailed("the questionnaire is not addressed to the request's sender")
    ops.decide(
        conn, reviewer, target.id, expected_version=target.version, decision=ActionStatus.APPROVED
    )
    before = wiring.now() - timedelta(minutes=2)
    third = runner.run_once()
    sent = ops.view_action(conn, reviewer, target.id)
    if sent.status is not ActionStatus.EXECUTED or third.problems:
        raise CheckFailed(f"executing: status {sent.status.value}, {third.problems}")
    subject = str(target.payload["subject"])
    arrived = wait_for(wiring, token, before, lambda e: e.subject == subject)
    if arrived is None:
        raise CheckFailed(f"the questionnaire did not arrive in {ARRIVAL_WAIT_S:.0f}s")
    report.ok(
        "execute",
        f"approved by the reviewer, sent by the agent through Graph, arrived: {subject!r}",
    )


def check_bad_token(report: Report, wiring: Wiring) -> None:
    bogus = f"not-a-token-{uuid.uuid4().hex}"
    try:
        wiring.mailbox(bogus).fetch_since(wiring.now())
    except ConnectorRejected as exc:
        if exc.status != 401:
            raise CheckFailed(f"expected HTTP 401, got {exc.status}: {exc}") from exc
        if bogus in str(exc):
            raise CheckFailed("the error repeats the token") from exc
        report.ok("bad token", f"refused with HTTP 401 ({exc})")
        return
    raise CheckFailed("Graph accepted a made-up token")


def run(env_file: Path, out: TextIO, *, wiring: Wiring | None = None) -> int:
    """0 if every check held, 1 if one failed, 2 if it could not start."""
    wiring = wiring or Wiring()
    try:
        settings = read_env_file(env_file)
    except EnvFileError as exc:
        out.write(f"error: {exc}\n")
        return 2
    report = Report(out)
    report.hide(settings.client_id, "[client id]")
    run_id = wiring.now().strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    report.line(f"Countersign Graph live check, run {run_id}, as a signed-in person (/me)")

    state: dict[str, Any] = {}

    def signing_in() -> None:
        state["token"] = sign_in(report, wiring, settings)
        state["address"] = own_address(report, wiring, state["token"])
        report.ok("sign-in", "signed in; the token carries Mail.Read and Mail.Send")

    stages: list[tuple[str, Callable[[], None]]] = [
        ("sign-in", signing_in),
        ("read", lambda: state.__setitem__("inbox", check_read(report, wiring, state["token"]))),
        ("since", lambda: check_since(report, wiring, state["token"], state["inbox"])),
        (
            "send",
            lambda: state.__setitem__(
                "own", check_send(report, wiring, state["token"], state["address"], run_id)
            ),
        ),
        (
            "full run",
            lambda: check_full_run(report, wiring, state["token"], state["own"], state["address"]),
        ),
        ("bad token", lambda: check_bad_token(report, wiring)),
    ]
    for name, stage in stages:
        try:
            stage()
        except CheckFailed as exc:
            report.fail(name, str(exc))
        except (ConnectorError, DataError, httpx2.HTTPError) as exc:
            report.fail(name, f"{type(exc).__name__}: {exc}")
        if report.failed:
            report.line("Stopped. Nothing after this stage ran.")
            return 1
    report.line("Every check held.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    args = parser.parse_args(argv)
    return run(args.env_file, sys.stdout)


if __name__ == "__main__":
    sys.exit(main())
