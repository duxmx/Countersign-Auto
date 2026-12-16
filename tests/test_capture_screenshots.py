"""``scripts/capture_screenshots.py``: the helpers that need no browser.

The capture itself needs Playwright and an installed browser, so it runs by
hand, not in CI. What runs here is what keeps it safe: it reads the demo
keys without printing them, and it clears every credential variable so the
agent it starts can only reach the mocks."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from countersign.config import CREDENTIAL_ENV_VARS

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "capture_screenshots.py"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("capture_screenshots", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


AGENT = "cs_0a1b2c3d_" + "a" * 43
REVIEWER = "cs_1a1b2c3d_" + "b" * 43
AUDITOR = "cs_2a1b2c3d_" + "c" * 43

INIT_OUTPUT = f"""Database ready: /tmp/demo.db
Keys are shown once. Store them now.
admin (admin): cs_3a1b2c3d_{"d" * 43}
agent (agent): {AGENT}
assistant (agent): cs_4a1b2c3d_{"e" * 43}
reviewer (reviewer): {REVIEWER}
auditor (auditor): {AUDITOR}
"""


def test_the_script_reads_each_demo_principals_key_by_name(script):
    keys = script.parse_keys(INIT_OUTPUT)
    assert keys["agent"] == AGENT
    assert keys["reviewer"] == REVIEWER
    assert keys["auditor"] == AUDITOR
    assert keys["assistant"] != AGENT  # "assistant (agent)" is not the agent


def test_the_script_stops_if_init_printed_no_reviewer_key(script):
    without = "\n".join(line for line in INIT_OUTPUT.splitlines() if "reviewer" not in line)
    with pytest.raises(SystemExit, match="reviewer"):
        script.parse_keys(without)


def test_a_missing_key_is_named_without_printing_the_others(script, capsys):
    without = "\n".join(line for line in INIT_OUTPUT.splitlines() if "auditor" not in line)
    with pytest.raises(SystemExit) as stopped:
        script.parse_keys(without)
    assert AGENT not in str(stopped.value)
    assert AGENT not in capsys.readouterr().out


def test_every_credential_is_cleared_so_the_agent_reaches_only_the_mocks(script, tmp_path):
    shell = dict.fromkeys(CREDENTIAL_ENV_VARS, "set-in-the-shell")
    shell["PATH"] = "/usr/bin"
    env = script.clean_env(shell, tmp_path / "demo.db")
    assert not set(CREDENTIAL_ENV_VARS) & env.keys()
    assert env["PATH"] == "/usr/bin"
    assert env["COUNTERSIGN_DB"] == str(tmp_path / "demo.db")
    assert Path(env["PYTHONPATH"]) == script.SRC


def test_the_dashboard_gets_a_free_local_port(script):
    port = script.free_port()
    assert 1024 <= port <= 65535
