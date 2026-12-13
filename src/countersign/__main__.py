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
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from countersign import operations as ops
from countersign.agent.runner import Agent
from countersign.auth import PermissionDenied, Role
from countersign.auth.principals import (
    AuthenticationError,
    BootstrapRefused,
    authenticate,
    bootstrap_admin,
)
from countersign.config import Settings, get_settings
from countersign.connectors.mock import MockTicketSystem
from countersign.connectors.registry import ConfigurationError, Connectors, build_connectors
from countersign.db import connect
from countersign.extraction.heuristic import HeuristicExtractor
from countersign.extraction.pipeline import build_extractor
from countersign.logs import configure_logging

# Loopback only, and not configurable: see ``web`` above.
HOST = "127.0.0.1"
DEFAULT_PORT = 8000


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
    web = commands.add_parser("web", help="serve the dashboard on 127.0.0.1")
    web.add_argument("--port", type=int, default=DEFAULT_PORT)
    commands.add_parser("demo", help="run the agent once over the synthetic sample emails")
    contract = commands.add_parser("openapi", help="print the REST API's OpenAPI document")
    contract.add_argument("--out", metavar="PATH", help="write it here, as UTF-8, instead")
    args = parser.parse_args(argv)
    settings = settings or get_settings()
    if args.command == "init":
        return _init(settings, args.admin_name, args.with_demo_principals)
    if args.command == "mcp":
        return _mcp(settings)
    if args.command == "web":
        return _web(settings, args.port, serve or _uvicorn)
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
        except BootstrapRefused as exc:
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


def _web(settings: Settings, port: int, serve: Callable[[Any, str, int], None]) -> int:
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
    print(f"Dashboard: http://{HOST}:{port}/ (Ctrl+C to stop)", flush=True)
    serve(create_app(settings), HOST, port)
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
