"""Check what the model-driven assistant is given, without paying for a model.

    python scripts/assistant_dry_check.py

Runs the real Claude Agent SDK with the options ``countersign assistant``
uses, against a scratch database, with an Anthropic API key that is
deliberately invalid. The session starts, starts Countersign's MCP server,
reports the tools it would give the model, and then fails at its first
model call. A refused key is not billed, so this costs nothing.

It checks the part the test suite cannot: that with the installed SDK the
session really has no built-in tool, and really has Countersign's. It
does not show how a model behaves; no model answers.

Needs ``requirements-assistant.txt``. Not run in CI: it starts the SDK's
bundled program and reaches Anthropic's API to be refused.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import os
import sys
import tempfile
from pathlib import Path

import anyio

from countersign import __main__ as cli
from countersign import assistant
from countersign.config import Settings

# Refused by the API before anything is billed. Not a secret.
INVALID_KEY = "invalid-key-for-the-dry-check"

# The tools docs/mcp.md lists. The session must offer exactly these.
EXPECTED = {
    "list_requests",
    "get_request",
    "list_actions",
    "get_action",
    "check_inbox",
    "assess_request",
    "plan_request",
    "propose_follow_up_email",
    "execute_action",
    "track_tickets",
}


def main() -> int:
    sdk = assistant.load_sdk()
    with tempfile.TemporaryDirectory() as scratch:
        settings = Settings(db_path=Path(scratch) / "countersign.db")
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            cli.main(["init", "--with-demo-principals"], settings=settings)
        key = next(
            line.partition(": ")[2]
            for line in printed.getvalue().splitlines()
            if line.startswith("assistant (agent): ")
        )
        settings = dataclasses.replace(settings, assistant_api_key=key)
        options = assistant.build_options(settings, max_turns=1, max_cost=0.01)
        # The session's own key, and a settings folder of its own so no
        # login on this machine can stand in for it.
        options["env"] = {
            "ANTHROPIC_API_KEY": INVALID_KEY,
            "CLAUDE_CONFIG_DIR": str(Path(scratch) / "claude-config"),
        }
        os.environ.pop("ANTHROPIC_API_KEY", None)
        outcome = anyio.run(lambda: assistant.run("Say hello.", options, sdk=sdk))

    offered = {tool.removeprefix(assistant.TOOL_PREFIX) for tool in outcome.tools_offered}
    checks = {
        "the session offered no tool that is not Countersign's": not outcome.stray_tools,
        "it offered exactly the tools docs/mcp.md lists": offered == EXPECTED,
        "no model answered: the run ended in an error": outcome.is_error,
        "nothing was billed": not outcome.cost_usd,
        "the model made no tool call": outcome.tool_calls == (),
    }
    print(f"claude-agent-sdk {sdk.__version__}")
    print("tools offered:", ", ".join(sorted(offered)) or "(none)")
    if outcome.stray_tools:
        print("not ours:", ", ".join(outcome.stray_tools))
    for name, passed in checks.items():
        print(f"  {'ok  ' if passed else 'FAIL'} {name}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
