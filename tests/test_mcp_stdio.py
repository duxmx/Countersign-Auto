"""``python -m countersign mcp`` in a child process, spoken to over its real
stdin and stdout by the MCP SDK's client, as a host such as Claude Code
would launch it (M7-REQ-06a). No model and no network."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import anyio
from mcp import Client, StdioServerParameters

from countersign import __main__ as cli
from countersign.config import Settings

SRC = Path(__file__).resolve().parents[1] / "src"


def demo_keys(settings: Settings, capsys) -> dict[str, str]:
    assert cli.main(["init", "--with-demo-principals"], settings=settings) == 0
    keys = {}
    for line in capsys.readouterr().out.splitlines():
        label, _, key = line.partition(": ")
        if key.startswith("cs_"):
            keys[label.split(" ")[0]] = key
    return keys


def test_the_server_speaks_mcp_over_stdio(tmp_path, capsys):
    """Covers: M7-REQ-06a, M7-REQ-01a"""
    db = tmp_path / "stdio.db"
    keys = demo_keys(Settings(db_path=db), capsys)
    env = {k: v for k, v in os.environ.items() if not k.startswith("COUNTERSIGN_")}
    env |= {
        "PYTHONPATH": str(SRC),
        "COUNTERSIGN_DB": str(db),
        "COUNTERSIGN_ASSISTANT_API_KEY": keys["assistant"],
    }
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "countersign", "mcp"], env=env
    )

    async def session():
        async with Client(params, read_timeout_seconds=60) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            listed = await client.call_tool("list_requests", {})
            return tools, listed, client.server_info

    tools, listed, info = anyio.run(session)
    assert len(tools) == 10 and "execute_action" in tools
    assert not listed.is_error
    assert listed.structured_content == {"requests": []}
    assert info.name == "countersign"
