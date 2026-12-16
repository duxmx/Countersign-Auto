"""Command line: ``python -m countersign <command>`` (M6-REQ-08).

``init``
    Create the database and the first administrator, and print its key once.
    ``--with-demo-principals`` also creates an agent and a reviewer, for
    trying the system locally.
``agent``
    Run the agent once (``--once``, the default) or every ``--interval``
    seconds, as the principal holding ``COUNTERSIGN_AGENT_API_KEY``.
``mcp``
    Serve the agent's tools to a model over stdio (M7), as the principal
    holding ``COUNTERSIGN_ASSISTANT_API_KEY``. Logs go to stderr; stdout
    carries the protocol.
``web``
    Serve the dashboard (M8), and the REST API (M9) at ``/api/v1``, on
    127.0.0.1 only: the session cookie is not marked Secure, because there
    is no HTTPS, so neither must be reachable from another machine
    (ADR-0015).
``openapi``
    Print the REST API's OpenAPI document, or write it to ``--out``. The
    copy in ``docs/openapi.json`` is this command's output, and a test
    keeps the two in step.
``principals list|add|deactivate`` and ``keys issue|revoke``
    Manage principals and keys (M10), as the administrator holding
    ``COUNTERSIGN_ADMIN_API_KEY``. Principals are named by name and keys by
    prefix, as ``principals list`` shows them. Nobody can deactivate itself
    or revoke its own last key (ADR-0017), so rotating a key is ``keys
    issue`` and then ``keys revoke`` on the old prefix.
``demo``
    Run the agent once, as the principal holding
    ``COUNTERSIGN_AGENT_API_KEY``, over a mock inbox of the twelve synthetic
    sample emails and a mock ticketing system, with rules-only extraction.
    Nothing leaves the machine and no model is called, whatever the
    environment holds.

Keys are printed once, at creation, and never stored in clear (ADR-0010).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from countersign import operations as ops
from countersign.agent.runner import Agent
from countersign.auth import PermissionDenied, Role
from countersign.auth.principals import (
    DEFAULT_KEY_LIFETIME_DAYS,
    MAX_KEY_LIFETIME_DAYS,
    AuthenticationError,
    BootstrapRefused,
    PrincipalKeys,
    authenticate,
    bootstrap_admin,
    recover_admin_key,
)
from countersign.config import Settings, get_settings
from countersign.connectors.mock import MockTicketSystem
from countersign.connectors.registry import ConfigurationError, Connectors, build_connectors
from countersign.db import connect
from countersign.db.connection import transaction
from countersign.db.errors import DataError, SchemaTooNewError
from countersign.db.models import ApiKey, IssuedKey, Principal
from countersign.extraction.heuristic import HeuristicExtractor
from countersign.extraction.pipeline import build_extractor
from countersign.logs import configure_logging

# Loopback only, and not configurable: see ``web`` above.
HOST = "127.0.0.1"
# Only with ``--container`` (ADR-0021).
CONTAINER_HOST = "0.0.0.0"
DEFAULT_PORT = 8000
# `principals list` marks a key this close to its expiry (M14-REQ-03b).
EXPIRES_SOON = timedelta(days=14)

# A key's prefix as ``principals list`` prints it. Checked before use so a
# whole key pasted by mistake is refused without being echoed back.
PREFIX = re.compile(r"[0-9a-f]{8}")


def main(
    argv: Sequence[str] | None = None,
    *,
    settings: Settings | None = None,
    sleep: Callable[[float], None] = time.sleep,
    serve: Callable[[Any, str, int], None] | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m countersign")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="create the database and the first administrator")
    init.add_argument("--admin-name", default="admin")
    init.add_argument(
        "--with-demo-principals",
        action="store_true",
        help="also create an agent and a reviewer, and print their keys",
    )
    agent = commands.add_parser("agent", help="run the agent")
    when = agent.add_mutually_exclusive_group()
    when.add_argument("--once", action="store_true", help="run once and exit (default)")
    when.add_argument("--interval", type=float, metavar="SECONDS", help="run repeatedly")
    commands.add_parser("mcp", help="serve the agent's tools to a model over stdio")
    assistant = commands.add_parser(
        "assistant",
        help="run a model against the tools on the Claude Agent SDK; billed by Anthropic",
    )
    assistant.add_argument("--task", help="what to ask the model (default: work the inbox once)")
    assistant.add_argument("--model", help="the model to run (default: the cheapest current one)")
    assistant.add_argument("--max-turns", type=int, default=None, help="stop after this many turns")
    assistant.add_argument(
        "--max-cost", type=float, default=None, help="stop at this cost estimate, in USD"
    )
    web = commands.add_parser("web", help="serve the dashboard on 127.0.0.1")
    web.add_argument("--port", type=int, default=DEFAULT_PORT)
    web.add_argument(
        "--container",
        action="store_true",
        help="listen on every interface of a container whose port the host"
        " publishes on 127.0.0.1 only (ADR-0021)",
    )
    commands.add_parser("demo", help="run the agent once over the synthetic sample emails")
    contract = commands.add_parser("openapi", help="print the REST API's OpenAPI document")
    contract.add_argument("--out", metavar="PATH", help="write it here, as UTF-8, instead")
    days_help = (
        f"how long the key lasts, 1 to {MAX_KEY_LIFETIME_DAYS} days"
        f" (default {DEFAULT_KEY_LIFETIME_DAYS})"
    )
    people = commands.add_parser(
        "principals", help="list, add, deactivate, enrol or unlink principals"
    )
    people_commands = people.add_subparsers(dest="action", required=True)
    people_commands.add_parser("list", help="every principal and its keys, by prefix")
    add = people_commands.add_parser("add", help="add a principal and print its first key")
    add.add_argument("name")
    add.add_argument("--role", required=True, choices=[role.value for role in Role])
    add.add_argument("--days", type=int, default=DEFAULT_KEY_LIFETIME_DAYS, help=days_help)
    people_commands.add_parser("deactivate", help="stop a principal and its keys").add_argument(
        "name"
    )
    people_commands.add_parser(
        "enrol", help="print a one-time code that links a person's Microsoft account"
    ).add_argument("name")
    people_commands.add_parser(
        "unlink", help="remove a principal's Microsoft account and end its sessions"
    ).add_argument("name")
    keys = commands.add_parser("keys", help="issue, revoke or recover API keys")
    key_commands = keys.add_subparsers(dest="action", required=True)
    issue = key_commands.add_parser("issue", help="issue another key and print it")
    issue.add_argument("name")
    issue.add_argument("--days", type=int, default=DEFAULT_KEY_LIFETIME_DAYS, help=days_help)
    key_commands.add_parser(
        "recover",
        help="issue an administrator a key when every administrator key has expired;"
        " needs no key, and is refused while any administrator key works",
    ).add_argument("name")
    key_commands.add_parser("revoke", help="revoke the key with this prefix").add_argument("prefix")
    args = parser.parse_args(argv)
    settings = settings or get_settings()
    try:
        return _dispatch(args, settings, sleep, serve)
    except SchemaTooNewError as exc:
        # Every command opens the database, so every one can meet this.
        print(f"error: {exc}; upgrade Countersign to open it", file=sys.stderr)
        return 2


def _dispatch(
    args: argparse.Namespace,
    settings: Settings,
    sleep: Callable[[float], None],
    serve: Callable[[Any, str, int], None] | None,
) -> int:
    if (args.command, args.__dict__.get("action")) == ("keys", "recover"):
        return _recover(settings, args.name)
    if args.command in ("principals", "keys"):
        return _admin(settings, args)
    if args.command == "init":
        return _init(settings, args.admin_name, args.with_demo_principals)
    if args.command == "mcp":
        return _mcp(settings)
    if args.command == "assistant":
        return _assistant(settings, args)
    if args.command == "web":
        return _web(settings, args.port, serve or _uvicorn, container=args.container)
    if args.command == "demo":
        return _demo(settings)
    if args.command == "openapi":
        return _openapi(settings, args.out)
    return _agent(settings, args.interval, sleep)


def _init(settings: Settings, admin_name: str, demo: bool) -> int:
    conn = connect(settings.db_path)
    try:
        try:
            admin = bootstrap_admin(conn, name=admin_name)
        except (BootstrapRefused, DataError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"Database ready: {settings.db_path}")
        print("Keys are shown once. Store them now.")
        print(f"{admin.principal.name} (admin): {admin.raw_key}")
        if demo:
            demo = (
                ("agent", Role.AGENT),
                ("assistant", Role.AGENT),
                ("reviewer", Role.REVIEWER),
                ("auditor", Role.AUDITOR),
            )
            for name, role in demo:
                principal = ops.create_principal(conn, admin.principal, name=name, role=role)
                issued = ops.issue_key(conn, admin.principal, principal.id)
                print(f"{name} ({role.value}): {issued.raw_key}")
        print(
            f"Each key expires {_when(admin.key.expires_at)}."
            " Issue its replacement before then with `keys issue`."
        )
        return 0
    finally:
        conn.close()


def _agent(settings: Settings, interval: float | None, sleep: Callable[[float], None]) -> int:
    configure_logging(settings.log_level, secrets=settings.secret_values())
    if not settings.agent_api_key:
        print("error: set COUNTERSIGN_AGENT_API_KEY to the agent's key", file=sys.stderr)
        return 2
    try:
        connectors = build_connectors(settings)
    except ConfigurationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    conn = connect(settings.db_path)
    try:
        try:
            principal = authenticate(conn, settings.agent_api_key)
        except AuthenticationError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        agent = Agent(conn, principal, connectors, build_extractor(settings))
        while True:
            try:
                report = agent.run_once()
            except PermissionDenied as exc:
                # A reviewer's or admin's key: authenticated, but not the
                # agent. Said plainly rather than as a traceback.
                print(f"error: {exc}; use the agent's key", file=sys.stderr)
                return 2
            print(json.dumps(report.summary()), flush=True)
            if interval is None:
                return 0
            try:
                sleep(interval)
            except KeyboardInterrupt:
                return 0
    finally:
        conn.close()


def _mcp(settings: Settings) -> int:
    # Imported here: the MCP SDK takes seconds to import, and init and agent
    # do not need it.
    from countersign.mcp.server import StartRefused, build_server

    configure_logging(settings.log_level, secrets=settings.secret_values())
    if not settings.assistant_api_key:
        print("error: set COUNTERSIGN_ASSISTANT_API_KEY to the assistant's key", file=sys.stderr)
        return 2
    try:
        server = build_server(
            db_path=settings.db_path,
            raw_key=settings.assistant_api_key,
            connectors=build_connectors(settings),
            extractor=build_extractor(settings),
        )
    except (ConfigurationError, StartRefused) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    server.run("stdio")
    return 0


def _assistant(settings: Settings, args: argparse.Namespace) -> int:
    """Run a model against the tools, once (M16, ADR-0024).

    Exit 0 for a finished run, 1 for one that ended in an error, hit a
    bound or was offered a tool that is not ours, 2 when something it needs
    is missing. Nothing is started in the last case.
    """
    from countersign import assistant

    configure_logging(settings.log_level, secrets=settings.secret_values())
    if not settings.assistant_api_key:
        print("error: set COUNTERSIGN_ASSISTANT_API_KEY to the assistant's key", file=sys.stderr)
        return 2
    if not settings.anthropic_api_key:
        # Asked for by name: the SDK can also find a login on disk, and that
        # must not start a billed run by itself (as for the extractor).
        print("error: set ANTHROPIC_API_KEY; this command runs a model", file=sys.stderr)
        return 2
    try:
        sdk = assistant.load_sdk()
    except ImportError:
        print(f"error: {assistant.INSTALL_HINT}", file=sys.stderr)
        return 2
    max_turns = assistant.DEFAULT_MAX_TURNS if args.max_turns is None else args.max_turns
    max_cost = assistant.DEFAULT_MAX_COST_USD if args.max_cost is None else args.max_cost
    if max_turns < 1 or not max_cost > 0:
        print("error: --max-turns and --max-cost must be above zero", file=sys.stderr)
        return 2
    options = assistant.build_options(
        settings,
        model=args.model or settings.assistant_model,
        max_turns=max_turns,
        max_cost=max_cost,
    )
    import anyio

    outcome = anyio.run(
        lambda: assistant.run(args.task or assistant.DEFAULT_TASK, options, sdk=sdk)
    )
    if outcome.report:
        print(outcome.report)
    cost = "unknown" if outcome.cost_usd is None else f"{outcome.cost_usd:.4f} USD"
    print(
        f"\nModel {options['model']}: {outcome.turns} turns, {len(outcome.tool_calls)} tool calls,"
        f" cost estimate {cost}. Ended: {outcome.ended}."
    )
    if outcome.stray_tools:
        print(
            "error: the session offered the model tools that are not Countersign's: "
            + ", ".join(outcome.stray_tools),
            file=sys.stderr,
        )
    return 0 if outcome.ok else 1


def _admin(settings: Settings, args: argparse.Namespace) -> int:
    """One principal or key command, as the administrator (M10).

    Exit 1 when the change is refused, 2 when the key or the setup is wrong.
    The permission check is the operation's, not this function's.
    """
    configure_logging(settings.log_level, secrets=settings.secret_values())
    if not settings.admin_api_key:
        print("error: set COUNTERSIGN_ADMIN_API_KEY to an administrator's key", file=sys.stderr)
        return 2
    command = ADMIN_COMMANDS[(args.command, args.action)]
    conn = connect(settings.db_path)
    try:
        try:
            me = authenticate(conn, settings.admin_api_key)
            return command(conn, me, args)
        except AuthenticationError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except PermissionDenied as exc:
            print(f"error: {exc}; use an administrator's key", file=sys.stderr)
            return 2
        except DataError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    finally:
        conn.close()


def _recover(settings: Settings, name: str) -> int:
    """Issue an administrator a key when no administrator can act (ADR-0022).

    The one principal or key command that reads no key: it exists for the
    moment nobody has one that works, and the data layer refuses it at any
    other moment.
    """
    configure_logging(settings.log_level, secrets=settings.secret_values())
    conn = connect(settings.db_path)
    try:
        try:
            issued = recover_admin_key(conn, name=name)
        except DataError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"Recovered {issued.principal.name}. The audit log records this.")
        _print_key(issued)
        return 0
    finally:
        conn.close()


def _key_line(key: ApiKey, at: datetime) -> str:
    """One key in the listing: its prefix and dates, never the key."""
    line = f"  key {key.prefix}  issued {_when(key.created_at)}"
    if key.revoked_at:
        return line + f"  revoked {_when(key.revoked_at)}"
    expires = datetime.fromisoformat(key.expires_at)
    if expires <= at:
        return line + f"  EXPIRED {_when(key.expires_at)}"
    line += f"  expires {_when(key.expires_at)}"
    if expires - at <= EXPIRES_SOON:
        line += "  (soon: issue its replacement)"
    return line


def _list_principals(conn: Any, me: Principal, args: argparse.Namespace) -> int:
    listing = ops.view_principals(conn, me)
    links = ops.view_links(conn, me)
    at = datetime.now(UTC)
    width = max((len(entry.principal.name) for entry in listing), default=0)
    for entry in listing:
        print(_principal_line(entry, width))
        link = links.get(entry.principal.id)
        if link is not None:
            print(f"  microsoft {link.username}  linked {_when(link.linked_at)}")
        for key in entry.keys:
            print(_key_line(key, at))
    return 0


def _principal_line(entry: PrincipalKeys, width: int) -> str:
    p = entry.principal
    state = "active" if p.active else "deactivated"
    return f"{p.name.ljust(width)}  {p.role.ljust(8)}  {state}"


def _add_principal(conn: Any, me: Principal, args: argparse.Namespace) -> int:
    # One transaction, so a principal is never left without its first key.
    with transaction(conn):
        principal = ops.create_principal(conn, me, name=args.name, role=Role(args.role))
        issued = ops.issue_key(conn, me, principal.id, lifetime_days=args.days)
    _print_key(issued)
    return 0


def _deactivate_principal(conn: Any, me: Principal, args: argparse.Namespace) -> int:
    target = ops.find_principal(conn, me, args.name)
    if not target.active:
        print(f"error: {target.name} is already deactivated", file=sys.stderr)
        return 1
    ops.deactivate_principal(conn, me, target.id, expected_version=target.version)
    print(f"Deactivated {target.name}. Its keys no longer work.")
    return 0


def _enrol(conn: Any, me: Principal, args: argparse.Namespace) -> int:
    target = ops.find_principal(conn, me, args.name)
    issued = ops.issue_enrolment_code(conn, me, target.id)
    print(f"Enrolment code for {target.name}. It is shown once and works once,")
    print(f"until {_when(issued.expires_at)}:")
    print(issued.code)
    print(
        f"Give it to {target.name} yourself, or over a channel you trust. They sign in to"
        " the dashboard with Microsoft and type it when asked."
    )
    return 0


def _unlink(conn: Any, me: Principal, args: argparse.Namespace) -> int:
    target = ops.find_principal(conn, me, args.name)
    link = ops.view_links(conn, me).get(target.id)
    if link is None:
        print(f"error: {target.name} is not linked to a Microsoft account", file=sys.stderr)
        return 1
    ops.unlink_identity(conn, me, link.id, expected_version=link.version)
    print(f"Unlinked {target.name} from {link.username}. Its dashboard sessions end now.")
    return 0


def _issue_key(conn: Any, me: Principal, args: argparse.Namespace) -> int:
    target = ops.find_principal(conn, me, args.name)
    _print_key(ops.issue_key(conn, me, target.id, lifetime_days=args.days))
    return 0


def _revoke_key(conn: Any, me: Principal, args: argparse.Namespace) -> int:
    if PREFIX.fullmatch(args.prefix) is None:
        # Not echoed: it may be a whole key, pasted in the wrong place.
        print(
            "error: give the key's 8-character prefix, as `principals list` shows it;"
            " never put a key on the command line",
            file=sys.stderr,
        )
        return 1
    key = ops.find_api_key(conn, me, args.prefix)
    if key.revoked_at:
        print(f"error: key {key.prefix} is already revoked", file=sys.stderr)
        return 1
    ops.revoke_key(conn, me, key.id, expected_version=key.version)
    print(f"Revoked key {key.prefix}. It no longer works.")
    return 0


def _print_key(issued: IssuedKey) -> None:
    print("Keys are shown once. Store them now.")
    print(f"{issued.principal.name} ({issued.principal.role}): {issued.raw_key}")
    print(f"It expires {_when(issued.key.expires_at)}. Issue its replacement before then.")


def _when(stamp: str) -> str:
    """A stored UTC timestamp as ``2026-12-14 09:12 UTC``."""
    return datetime.fromisoformat(stamp).astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


ADMIN_COMMANDS: dict[tuple[str, str], Callable[[Any, Principal, argparse.Namespace], int]] = {
    ("principals", "list"): _list_principals,
    ("principals", "add"): _add_principal,
    ("principals", "deactivate"): _deactivate_principal,
    ("principals", "enrol"): _enrol,
    ("principals", "unlink"): _unlink,
    ("keys", "issue"): _issue_key,
    ("keys", "revoke"): _revoke_key,
}


def _web(
    settings: Settings,
    port: int,
    serve: Callable[[Any, str, int], None],
    *,
    container: bool = False,
) -> int:
    # Imported here, like the MCP server: init and agent do not need it.
    from countersign.web import create_app

    configure_logging(settings.log_level, secrets=settings.secret_values())
    conn = connect(settings.db_path)
    try:
        principals = conn.execute("SELECT COUNT(*) FROM principals").fetchone()[0]
    finally:
        conn.close()
    if not principals:
        print(
            "error: nobody can sign in yet; run `python -m countersign init` first",
            file=sys.stderr,
        )
        return 2
    from countersign.auth.oidc import oidc_config

    # Microsoft sends people back to localhost, the only plain-HTTP address
    # it accepts, and the dashboard still binds 127.0.0.1 only.
    origin = f"http://localhost:{port}"
    try:
        # Its own two names and no other, so a page elsewhere cannot reach
        # it by pointing a name of its own at this machine.
        hosts = (f"localhost:{port}", f"{HOST}:{port}")
        app = create_app(settings, origin=origin, allowed_hosts=hosts)
        sso = oidc_config(settings) is not None
    except ConfigurationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    url = f"{origin}/" if sso else f"http://{HOST}:{port}/"
    mode = "people sign in with Microsoft" if sso else "demo mode: people sign in with a key"
    print(f"Dashboard: {url} ({mode}; Ctrl+C to stop)", flush=True)
    # Inside a container 127.0.0.1 is the container's own loopback, which a
    # published port cannot reach. The dashboard still answers only to the
    # two names above, and the host publishes the port on its loopback
    # (ADR-0021).
    serve(app, CONTAINER_HOST if container else HOST, port)
    return 0


def _openapi(settings: Settings, out: str | None) -> int:
    from countersign.api import create_api

    document = json.dumps(create_api(settings).openapi(), indent=2) + "\n"
    if out is None:
        sys.stdout.write(document)
    else:
        # A file, not a shell redirect: PowerShell 5.1 would write UTF-16.
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(document)
    return 0


def _uvicorn(app: Any, host: str, port: int) -> None:
    import uvicorn

    uvicorn.run(app, host=host, port=port)


def _demo(settings: Settings) -> int:
    from countersign.demo import sample_mailbox

    configure_logging(settings.log_level, secrets=settings.secret_values())
    if not settings.agent_api_key:
        print("error: set COUNTERSIGN_AGENT_API_KEY to the agent's key", file=sys.stderr)
        return 2
    connectors = Connectors(mailbox=sample_mailbox(datetime.now(UTC)), tickets=MockTicketSystem())
    conn = connect(settings.db_path)
    try:
        try:
            principal = authenticate(conn, settings.agent_api_key)
            report = Agent(conn, principal, connectors, HeuristicExtractor()).run_once()
        except AuthenticationError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except PermissionDenied as exc:
            print(f"error: {exc}; use the agent's key", file=sys.stderr)
            return 2
        print(json.dumps(report.summary()), flush=True)
        print("Synthetic sample data. Review it with: python -m countersign web")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
