"""The command line, ``python -m countersign`` (M6-REQ-08).

Run through ``main(argv)`` in process, against a database in ``tmp_path``
and the mock connectors. No test opens a socket.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fakes.inbox import sample_inbox
from starlette.testclient import TestClient

from countersign import __main__ as cli
from countersign.auth import Role
from countersign.auth.principals import authenticate
from countersign.config import Settings
from countersign.connectors.mock import MockTicketSystem
from countersign.connectors.registry import Connectors
from countersign.db import connect
from countersign.logs import REDACTED, ROOT_LOGGER


@pytest.fixture(autouse=True)
def _restore_logger():
    """``agent`` configures the package logger; put it back afterwards."""
    logger = logging.getLogger(ROOT_LOGGER)
    saved = (list(logger.handlers), logger.level, logger.propagate)
    yield
    logger.handlers[:], logger.level, logger.propagate = saved


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(db_path=tmp_path / "countersign.db")


def keys_from(output: str) -> dict[str, str]:
    """``name (role): key`` lines, as ``init`` prints them."""
    keys = {}
    for line in output.splitlines():
        label, _, key = line.partition(": ")
        if label.endswith(")") and key.startswith("cs_"):
            keys[label.split(" ")[0]] = key
    return keys


def principal_for(settings: Settings, key: str):
    conn = connect(settings.db_path)
    try:
        return authenticate(conn, key)
    finally:
        conn.close()


def initialise(settings, capsys, *extra: str) -> dict[str, str]:
    assert cli.main(["init", *extra], settings=settings) == 0
    return keys_from(capsys.readouterr().out)


def test_init_creates_the_database_and_prints_a_working_admin_key(settings, capsys):
    """Covers: M6-REQ-08a"""
    keys = initialise(settings, capsys)
    assert list(keys) == ["admin"]
    assert settings.db_path.exists()
    assert principal_for(settings, keys["admin"]).role == Role.ADMIN


def test_init_stores_no_key_in_clear(settings, capsys):
    """The key is printed once and only its hash is kept (ADR-0010).

    Covers: M6-REQ-08a
    """
    key = initialise(settings, capsys)["admin"]
    conn = sqlite3.connect(settings.db_path)
    try:
        dump = "\n".join(conn.iterdump())
    finally:
        conn.close()
    assert key not in dump


def test_init_refuses_a_second_time(settings, capsys):
    """A second admin is made by the first, not by re-running init.

    Covers: M6-REQ-08a
    """
    initialise(settings, capsys)
    assert cli.main(["init"], settings=settings) == 1
    captured = capsys.readouterr()
    assert "error:" in captured.err
    assert keys_from(captured.out) == {}


def test_init_with_demo_principals_prints_an_agent_and_a_reviewer(settings, capsys):
    """Covers: M6-REQ-08a, M7-REQ-06b"""
    keys = initialise(settings, capsys, "--with-demo-principals")
    assert set(keys) == {"admin", "agent", "assistant", "reviewer", "auditor"}
    assert principal_for(settings, keys["agent"]).role == Role.AGENT
    # Same role as the agent, its own name: the audit trail tells a model's
    # actions apart (M7-REQ-06b).
    assert principal_for(settings, keys["assistant"]).role == Role.AGENT
    assert principal_for(settings, keys["reviewer"]).role == Role.REVIEWER
    # Read-only, to try the dashboard without decision controls (M8).
    assert principal_for(settings, keys["auditor"]).role == Role.AUDITOR


@pytest.fixture
def demo(settings, capsys, monkeypatch) -> dict[str, str]:
    """An initialised database, and the mock connectors with the sample inbox
    in place of the empty mailbox the zero-credential defaults give."""
    keys = initialise(settings, capsys, "--with-demo-principals")
    monkeypatch.setattr(
        cli,
        "build_connectors",
        lambda _settings: Connectors(mailbox=sample_inbox(), tickets=MockTicketSystem()),
    )
    return keys


def with_key(settings: Settings, key: str | None) -> Settings:
    return Settings(db_path=settings.db_path, agent_api_key=key)


def test_agent_once_runs_the_workflow_and_prints_a_summary(settings, demo, capsys):
    """Covers: M6-REQ-08b"""
    assert cli.main(["agent", "--once"], settings=with_key(settings, demo["agent"])) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["new_requests"] == 12
    assert summary["planned"] > 0
    assert summary["problems"] == 0


def test_agent_without_a_key_says_which_variable_to_set(settings, demo, capsys):
    """Covers: M6-REQ-08b"""
    assert cli.main(["agent"], settings=with_key(settings, None)) == 2
    assert "COUNTERSIGN_AGENT_API_KEY" in capsys.readouterr().err


def test_agent_with_a_wrong_key_is_refused(settings, demo, capsys):
    """Covers: M6-REQ-08b, ADR-0010"""
    assert cli.main(["agent"], settings=with_key(settings, "cs_not-a-real-key")) == 2
    captured = capsys.readouterr()
    assert "error:" in captured.err
    assert captured.out == ""


def test_agent_with_a_reviewers_key_is_refused_and_does_nothing(settings, demo, capsys):
    """Authenticated, but not the agent: the permission table says no.

    Covers: M6-REQ-08b, ADR-0001
    """
    assert cli.main(["agent"], settings=with_key(settings, demo["reviewer"])) == 2
    assert "agent's key" in capsys.readouterr().err
    conn = connect(settings.db_path)
    try:
        assert conn.execute("SELECT count(*) FROM vendor_requests").fetchone()[0] == 0
    finally:
        conn.close()


def test_agent_on_an_interval_repeats_until_interrupted(settings, demo, capsys):
    """Covers: M6-REQ-08b"""
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 3:
            raise KeyboardInterrupt

    argv = ["agent", "--interval", "30"]
    assert cli.main(argv, settings=with_key(settings, demo["agent"]), sleep=sleep) == 0
    runs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert waits == [30, 30, 30]
    assert len(runs) == 3
    assert runs[0]["new_requests"] == 12
    # The same inbox again: nothing new the second time (ADR-0002).
    assert runs[1]["new_requests"] == 0


def test_agent_logs_as_json_with_its_key_redacted(settings, demo, capsys):
    """Covers: M6-REQ-08b, M5-REQ-06"""
    key = demo["agent"]
    assert cli.main(["agent"], settings=with_key(settings, key)) == 0
    capsys.readouterr()
    logging.getLogger(f"{ROOT_LOGGER}.test").warning("leaked %s", key)
    line = capsys.readouterr().err.strip().splitlines()[-1]
    assert json.loads(line)["event"] == f"leaked {REDACTED}"
    assert key not in line


def test_once_and_interval_cannot_be_combined(settings, capsys):
    """Covers: M6-REQ-08b"""
    with pytest.raises(SystemExit) as exit_:
        cli.main(["agent", "--once", "--interval", "5"], settings=settings)
    assert exit_.value.code == 2


def test_python_dash_m_runs_the_entry_point(tmp_path):
    """The real ``python -m countersign``, in a child process, from source.

    Covers: M6-REQ-08a
    """
    src = Path(__file__).resolve().parents[1] / "src"
    env = {k: v for k, v in os.environ.items() if not k.startswith("COUNTERSIGN_")}
    env |= {"PYTHONPATH": str(src), "COUNTERSIGN_DB": str(tmp_path / "cli.db")}
    done = subprocess.run(
        [sys.executable, "-m", "countersign", "init"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert list(keys_from(done.stdout)) == ["admin"]
    assert (tmp_path / "cli.db").exists()


def with_assistant_key(settings: Settings, key: str | None) -> Settings:
    return Settings(db_path=settings.db_path, assistant_api_key=key)


def test_mcp_without_a_key_says_which_variable_to_set(settings, demo, capsys):
    """Covers: M7-REQ-06a"""
    assert cli.main(["mcp"], settings=with_assistant_key(settings, None)) == 2
    assert "COUNTERSIGN_ASSISTANT_API_KEY" in capsys.readouterr().err


def test_mcp_refuses_a_reviewers_key_before_serving(settings, demo, capsys):
    """Covers: M7-REQ-02b, M7-REQ-06a, ADR-0013"""
    assert cli.main(["mcp"], settings=with_assistant_key(settings, demo["reviewer"])) == 2
    captured = capsys.readouterr()
    assert "assistant.serve" in captured.err
    assert captured.out == ""


# web and demo (M8) ---------------------------------------------------------


def test_web_serves_the_dashboard_on_loopback_only(settings, capsys):
    """Covers: M8-REQ-06a, ADR-0015"""
    initialise(settings, capsys)
    served = []
    assert cli.main(["web"], settings=settings, serve=lambda *a: served.append(a)) == 0
    ((app, host, port),) = served
    assert (host, port) == ("127.0.0.1", 8000)
    assert "http://127.0.0.1:8000/" in capsys.readouterr().out
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        response = client.get("/sign-in")
    assert response.status_code == 200
    assert "default-src 'none'" in response.headers["content-security-policy"]


def test_web_answers_only_to_its_own_names(settings, capsys):
    """A page on another site can point a name of its own at 127.0.0.1 and
    reach a server that only listens locally (DNS rebinding). The dashboard
    answers to localhost and 127.0.0.1 on its port, and nothing else.

    Covers: M8-REQ-07, ADR-0015
    """
    initialise(settings, capsys)
    served = []
    cli.main(["web", "--port", "9001"], settings=settings, serve=lambda *a: served.append(a))
    ((app, _, _),) = served
    for own in ("http://127.0.0.1:9001", "http://localhost:9001"):
        with TestClient(app, base_url=own) as client:
            assert client.get("/sign-in").status_code == 200
    for other in ("http://attacker.example:9001", "http://127.0.0.1:8000", "http://localhost"):
        with TestClient(app, base_url=other) as client:
            for path in ("/sign-in", "/api/v1/health", "/static/countersign.css"):
                refused = client.get(path)
                assert refused.status_code == 400, (other, path)
                assert "default-src 'none'" in refused.headers["content-security-policy"]


def test_web_in_a_container_listens_inside_it_and_still_answers_only_to_its_names(settings, capsys):
    """A container's own loopback cannot be reached through a published
    port, so there the dashboard listens on every interface of the
    container. It still refuses any name but its two.

    Covers: ADR-0021, ADR-0015
    """
    initialise(settings, capsys)
    served = []
    assert (
        cli.main(["web", "--container"], settings=settings, serve=lambda *a: served.append(a)) == 0
    )
    ((app, host, port),) = served
    assert (host, port) == ("0.0.0.0", 8000)
    with TestClient(app, base_url="http://localhost:8000") as client:
        assert client.get("/sign-in").status_code == 200
    with TestClient(app, base_url="http://192.0.2.10:8000") as client:
        assert client.get("/sign-in").status_code == 400


def test_the_lock_file_pins_every_runtime_dependency():
    """The container installs from ``requirements.lock`` with hashes
    required, so a dependency missing from it would fail the build.

    Covers: JD-R5
    """
    import re
    from pathlib import Path

    root = Path(cli.__file__).resolve().parents[2]
    wanted = {
        re.split(r"[\[<>=!~ ]", line, maxsplit=1)[0].lower()
        for line in (root / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    }
    lock = (root / "requirements.lock").read_text(encoding="utf-8")
    pinned = {name.lower() for name in re.findall(r"^([A-Za-z0-9_.-]+)==", lock, re.M)}
    assert wanted <= pinned, wanted - pinned
    assert "--hash=sha256:" in lock


def test_web_takes_a_port_but_not_a_host(settings, capsys):
    """Covers: M8-REQ-06a, ADR-0015"""
    initialise(settings, capsys)
    served = []
    assert (
        cli.main(["web", "--port", "9001"], settings=settings, serve=lambda *a: served.append(a))
        == 0
    )
    assert served[0][1:] == ("127.0.0.1", 9001)
    with pytest.raises(SystemExit):
        cli.main(["web", "--host", "0.0.0.0"], settings=settings, serve=lambda *a: None)


def test_web_before_init_says_what_to_run(settings, capsys):
    """Covers: M8-REQ-06a"""
    served = []
    assert cli.main(["web"], settings=settings, serve=lambda *a: served.append(a)) == 2
    assert "run `python -m countersign init` first" in capsys.readouterr().err
    assert served == []


def counts(settings):
    conn = connect(settings.db_path)
    try:
        return {
            "requests": conn.execute("SELECT COUNT(*) FROM vendor_requests").fetchone()[0],
            "pending": conn.execute(
                "SELECT COUNT(*) FROM proposed_actions WHERE status = 'pending'"
            ).fetchone()[0],
            "senders": {r[0] for r in conn.execute("SELECT sender FROM vendor_requests")},
            "extractors": {r[0] for r in conn.execute("SELECT extractor FROM extractions")},
        }
    finally:
        conn.close()


def test_demo_leaves_the_twelve_samples_waiting_for_review(settings, capsys):
    """Covers: M8-REQ-06b, M8-REQ-06c"""
    keys = initialise(settings, capsys, "--with-demo-principals")
    assert cli.main(["demo"], settings=with_key(settings, keys["agent"])) == 0
    summary = json.loads(capsys.readouterr().out.splitlines()[0])
    assert (summary["new_requests"], summary["planned"]) == (12, 12)
    seen = counts(settings)
    assert (seen["requests"], seen["pending"]) == (12, 24)
    assert all(sender.endswith(".example") for sender in seen["senders"])


def test_demo_twice_adds_nothing(settings, capsys):
    """Covers: M8-REQ-06b, ADR-0002"""
    keys = initialise(settings, capsys, "--with-demo-principals")
    assert cli.main(["demo"], settings=with_key(settings, keys["agent"])) == 0
    assert cli.main(["demo"], settings=with_key(settings, keys["agent"])) == 0
    assert (counts(settings)["requests"], counts(settings)["pending"]) == (12, 24)


def test_demo_calls_no_model_even_with_a_key_set(settings, capsys):
    """Covers: M8-REQ-06b, ADR-0006"""
    keys = initialise(settings, capsys, "--with-demo-principals")
    live = Settings(
        db_path=settings.db_path, agent_api_key=keys["agent"], anthropic_api_key="sk-ant-test"
    )
    assert cli.main(["demo"], settings=live) == 0
    assert counts(settings)["extractors"] == {"heuristic"}


@pytest.mark.parametrize("who", [None, "reviewer", "cs_not-a-real-key"])
def test_demo_without_the_agents_key_does_nothing(settings, capsys, who):
    """Covers: M8-REQ-06b"""
    keys = initialise(settings, capsys, "--with-demo-principals")
    key = keys.get(who, who)
    assert cli.main(["demo"], settings=with_key(settings, key)) == 2
    assert counts(settings)["requests"] == 0


def test_web_says_which_way_people_sign_in(settings, capsys):
    """Covers: M13-REQ-01b"""
    initialise(settings, capsys)
    cli.main(["web"], settings=settings, serve=lambda *a: None)
    assert "demo mode: people sign in with a key" in capsys.readouterr().out


def test_web_with_single_sign_on_points_people_at_localhost(settings, capsys):
    """Microsoft accepts plain HTTP only for localhost, so that is the
    address people must open; the server still binds 127.0.0.1 only.

    Covers: M13-REQ-01a
    """
    initialise(settings, capsys)
    sso = dataclasses.replace(
        settings,
        oidc_tenant_id="11111111-2222-3333-4444-555555555555",
        oidc_client_id="client",
        oidc_client_secret="secret",
    )
    served = []
    assert cli.main(["web", "--port", "9001"], settings=sso, serve=lambda *a: served.append(a)) == 0
    assert served[0][1:] == ("127.0.0.1", 9001)
    out = capsys.readouterr().out
    assert "http://localhost:9001/" in out
    assert "people sign in with Microsoft" in out
    assert "secret" not in out


def test_web_refuses_single_sign_on_half_set_up(settings, capsys):
    """Covers: M13-REQ-01c"""
    initialise(settings, capsys)
    half = dataclasses.replace(settings, oidc_client_id="client")
    served = []
    assert cli.main(["web"], settings=half, serve=lambda *a: served.append(a)) == 2
    assert served == []
    err = capsys.readouterr().err
    assert err.startswith("error: single sign-on is partly configured")
    assert "COUNTERSIGN_OIDC_TENANT_ID" in err
