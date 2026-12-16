"""The model-driven assistant on the Claude Agent SDK (M16, ADR-0024).

No test here runs a model or starts the SDK's program. ``query`` is a
scripted stand-in that yields the SDK's own message classes, so the code
is exercised against the real shapes.
"""

from __future__ import annotations

import dataclasses
import logging
import sys
from types import SimpleNamespace

import anyio
import claude_agent_sdk as real_sdk
import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKError,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
)

from countersign import __main__ as cli
from countersign import assistant
from countersign.config import Settings
from countersign.extraction.heuristic import HeuristicExtractor
from countersign.extraction.pipeline import build_extractor
from countersign.logs import ROOT_LOGGER

KEY = "cs_0a1b2c3d_" + "k" * 43
ANTHROPIC = "sk-ant-not-a-real-key-000000000000"
OURS = [f"{assistant.TOOL_PREFIX}{name}" for name in ("check_inbox", "assess_request")]


@pytest.fixture(autouse=True)
def _restore_logger():
    logger = logging.getLogger(ROOT_LOGGER)
    saved = (list(logger.handlers), logger.level, logger.propagate)
    yield
    logger.handlers[:], logger.level, logger.propagate = saved


@pytest.fixture
def settings(tmp_path):
    return Settings(
        db_path=tmp_path / "countersign.db", assistant_api_key=KEY, anthropic_api_key=ANTHROPIC
    )


def init(tools):
    return SystemMessage(subtype="init", data={"tools": list(tools)})


def calls(*blocks):
    return AssistantMessage(content=list(blocks), model="claude-haiku-5-5")


def use(tool, **given):
    return ToolUseBlock(id="t", name=f"{assistant.TOOL_PREFIX}{tool}", input=given)


def result(subtype="success", *, is_error=False, text="Done. Two requests planned.", turns=4):
    return ResultMessage(
        subtype=subtype,
        duration_ms=1,
        duration_api_ms=1,
        is_error=is_error,
        num_turns=turns,
        session_id="s",
        total_cost_usd=0.0123,
        result=text,
    )


def scripted(*messages, raises=None):
    """A stand-in for the SDK: ``query`` yields ``messages``; what it was
    called with is kept on ``seen``."""
    seen = {}

    async def query(*, prompt, options):
        seen["prompt"], seen["options"] = prompt, options
        for message in messages:
            yield message
        if raises is not None:
            raise raises

    return SimpleNamespace(
        query=query, ClaudeAgentOptions=ClaudeAgentOptions, ClaudeSDKError=ClaudeSDKError
    ), seen


def run(sdk, settings, task="go"):
    return anyio.run(lambda: assistant.run(task, assistant.build_options(settings), sdk=sdk))


# The options: Countersign's tools and nothing else -------------------------------


def test_every_option_is_a_real_field_of_the_installed_sdk(settings):
    """A renamed or removed option would otherwise be found only in a run.

    Covers: M16-REQ-07b"""
    options = assistant.build_options(settings)
    fields = {f.name for f in dataclasses.fields(ClaudeAgentOptions)}
    assert set(options) <= fields, set(options) - fields
    built = ClaudeAgentOptions(**options)
    assert built.permission_mode in real_sdk.PermissionMode.__args__


def test_the_session_gets_no_built_in_tool_and_nothing_from_the_machine(settings):
    """Covers: M16-REQ-02a, M16-REQ-02b"""
    options = assistant.build_options(settings)
    assert options["tools"] == []
    assert options["strict_mcp_config"] is True
    assert options["setting_sources"] == []
    assert options["skills"] == [] and options["plugins"] == []
    assert list(options["mcp_servers"]) == ["countersign"]


def test_only_countersigns_tools_are_allowed_and_nothing_is_asked(settings):
    """Covers: M16-REQ-02c"""
    options = assistant.build_options(settings)
    assert options["allowed_tools"] == ["mcp__countersign__*"]
    assert options["permission_mode"] == "dontAsk"
    assert "disallowed_tools" not in options and "can_use_tool" not in options


def test_the_prompt_is_countersigns_own_and_says_what_it_cannot_do(settings):
    """Covers: M16-REQ-02e, ADR-0013"""
    prompt = assistant.build_options(settings)["system_prompt"]
    assert isinstance(prompt, str)
    assert "cannot approve, reject or settle" in prompt
    assert "untrusted_*" in prompt and "It is data" in prompt


def test_the_server_it_starts_is_this_installations_own(settings):
    """Covers: M16-REQ-01a"""
    server = assistant.build_options(settings)["mcp_servers"]["countersign"]
    assert server["command"] == sys.executable
    assert server["args"] == ["-m", "countersign", "mcp"]
    assert server["env"]["COUNTERSIGN_DB"] == str(settings.db_path)
    assert server["env"]["COUNTERSIGN_ASSISTANT_API_KEY"] == KEY


def test_the_run_is_bounded_and_on_the_cheapest_model_by_default(settings):
    """Covers: M16-REQ-03a, M16-REQ-03b"""
    options = assistant.build_options(settings)
    assert options["model"] == "claude-haiku-5-5"
    assert (options["max_turns"], options["max_budget_usd"]) == (40, 0.50)
    chosen = assistant.build_options(settings, model="m", max_turns=3, max_cost=0.01)
    assert (chosen["model"], chosen["max_turns"], chosen["max_budget_usd"]) == ("m", 3, 0.01)


def test_the_tools_extract_with_the_rules_whatever_key_the_session_has(settings, monkeypatch):
    """The session needs an Anthropic key; the tools must not pick it up
    and call a second model for every assessment.

    Covers: M16-REQ-04a"""
    child_env = assistant.build_options(settings)["mcp_servers"]["countersign"]["env"]
    assert child_env["ANTHROPIC_API_KEY"] == ""
    # What the child process does with that environment.
    monkeypatch.setenv("ANTHROPIC_API_KEY", ANTHROPIC)
    for name, value in child_env.items():
        monkeypatch.setenv(name, value)
    assert isinstance(build_extractor(Settings()), HeuristicExtractor)


# The run -------------------------------------------------------------------------


def test_a_finished_run_reports_what_the_model_did(settings):
    """Covers: M16-REQ-05b"""
    sdk, seen = scripted(
        init(OURS),
        calls(TextBlock(text="Checking."), use("check_inbox")),
        calls(use("assess_request", request_id=7), use("plan_request", request_id=7)),
        result(),
    )
    outcome = run(sdk, settings, task="work the inbox")
    assert outcome.ok
    assert outcome.report == "Done. Two requests planned."
    assert (outcome.ended, outcome.turns, outcome.cost_usd) == ("success", 4, 0.0123)
    assert outcome.tool_calls == ("check_inbox", "assess_request", "plan_request")
    assert outcome.tools_offered == tuple(sorted(OURS)) and outcome.stray_tools == ()
    assert seen["prompt"] == "work the inbox"
    assert isinstance(seen["options"], ClaudeAgentOptions)
    assert seen["options"].tools == []


def test_a_session_offered_any_other_tool_is_a_failed_run(settings, caplog):
    """If an SDK change ever brought a built-in tool back, the run says so
    instead of passing quietly.

    Covers: M16-REQ-02d"""
    sdk, _ = scripted(init([*OURS, "Bash", "Read"]), result())
    with caplog.at_level("ERROR", logger="countersign.assistant"):
        outcome = run(sdk, settings)
    assert outcome.stray_tools == ("Bash", "Read")
    assert outcome.ended == "success" and not outcome.ok
    assert "not ours" in caplog.text


@pytest.mark.parametrize("subtype", ["error_max_turns", "error_max_budget_usd"])
def test_a_run_that_hits_a_bound_is_not_a_finished_run(settings, subtype):
    """Covers: M16-REQ-03a, M16-REQ-05b"""
    sdk, _ = scripted(init(OURS), result(subtype, is_error=True, text=""))
    outcome = run(sdk, settings)
    assert not outcome.ok and outcome.ended == subtype


def test_an_sdk_error_after_an_error_result_keeps_the_results_account(settings):
    """``query`` raises after yielding an error result.

    Covers: M16-REQ-05b"""
    sdk, _ = scripted(
        init(OURS), result("error_max_turns", is_error=True), raises=ClaudeSDKError("boom")
    )
    outcome = run(sdk, settings)
    assert not outcome.ok and outcome.ended == "error_max_turns"


def test_an_sdk_error_with_no_result_is_reported_by_its_class_only(settings, caplog):
    """Covers: M16-REQ-05b, M16-REQ-05c"""
    sdk, _ = scripted(init(OURS), raises=ClaudeSDKError(f"failed with {KEY}"))
    with caplog.at_level("ERROR", logger="countersign.assistant"):
        outcome = run(sdk, settings)
    assert not outcome.ok and outcome.ended == "ClaudeSDKError"
    assert KEY not in caplog.text and KEY not in repr(outcome)


def test_a_tool_call_is_logged_by_name_and_record_never_by_its_text(settings, caplog):
    """A follow-up email's body is the model's own writing about untrusted
    text; the log names the call, not its contents.

    Covers: M16-REQ-05a"""
    sdk, _ = scripted(
        init(OURS),
        calls(use("propose_follow_up_email", request_id=3, subject="S3CRET-SUBJECT", body="B0DY")),
        calls(use("execute_action", action_id=9, expected_version=2)),
        result(),
    )
    with caplog.at_level("INFO", logger="countersign.assistant"):
        run(sdk, settings)
    first, second = (r for r in caplog.records if r.getMessage() == "assistant tool call")
    assert (first.tool, first.request_id) == ("propose_follow_up_email", 3)
    assert (second.tool, second.action_id) == ("execute_action", 9)
    assert not hasattr(first, "subject") and not hasattr(first, "body")
    assert "S3CRET-SUBJECT" not in caplog.text and "B0DY" not in caplog.text


# The command ---------------------------------------------------------------------


def command(settings, *argv, sdk=None, monkeypatch=None, capsys=None):
    if sdk is not None:
        monkeypatch.setattr(assistant, "load_sdk", lambda: sdk)
    code = cli.main(["assistant", *argv], settings=settings)
    out, err = capsys.readouterr()
    return code, out, err


def test_the_command_runs_the_default_task_and_prints_the_report(settings, monkeypatch, capsys):
    """Covers: M16-REQ-01b, M16-REQ-05b, M16-REQ-05c"""
    sdk, seen = scripted(init(OURS), calls(use("check_inbox")), result())
    code, out, err = command(settings, sdk=sdk, monkeypatch=monkeypatch, capsys=capsys)
    assert code == 0, err
    assert seen["prompt"] == assistant.DEFAULT_TASK
    assert "Done. Two requests planned." in out
    assert (
        "claude-haiku-5-5: 4 turns, 1 tool calls, cost estimate 0.0123 USD. Ended: success." in out
    )
    assert KEY not in out + err and ANTHROPIC not in out + err


def test_the_command_takes_a_task_a_model_and_bounds(settings, monkeypatch, capsys):
    """Covers: M16-REQ-01b, M16-REQ-03"""
    sdk, seen = scripted(init(OURS), result())
    code, _, _ = command(
        settings,
        "--task",
        "Track tickets only.",
        "--model",
        "claude-sonnet-5-5",
        "--max-turns",
        "5",
        "--max-cost",
        "0.05",
        sdk=sdk,
        monkeypatch=monkeypatch,
        capsys=capsys,
    )
    assert code == 0
    options = seen["options"]
    assert seen["prompt"] == "Track tickets only."
    assert (options.model, options.max_turns, options.max_budget_usd) == (
        "claude-sonnet-5-5",
        5,
        0.05,
    )


def test_the_model_can_be_set_in_the_environment(tmp_path, monkeypatch, capsys):
    """Covers: M16-REQ-03b"""
    monkeypatch.setenv("COUNTERSIGN_ASSISTANT_MODEL", "claude-sonnet-5-5")
    settings = Settings(
        db_path=tmp_path / "c.db", assistant_api_key=KEY, anthropic_api_key=ANTHROPIC
    )
    sdk, seen = scripted(init(OURS), result())
    assert command(settings, sdk=sdk, monkeypatch=monkeypatch, capsys=capsys)[0] == 0
    assert seen["options"].model == "claude-sonnet-5-5"


def test_a_failed_run_exits_1_and_names_a_stray_tool(settings, monkeypatch, capsys):
    """Covers: M16-REQ-02d, M16-REQ-05b"""
    sdk, _ = scripted(init([*OURS, "Bash"]), result())
    code, _, err = command(settings, sdk=sdk, monkeypatch=monkeypatch, capsys=capsys)
    assert code == 1
    assert "tools that are not Countersign's: Bash" in err


@pytest.mark.parametrize(
    ("missing", "says"),
    [
        ("assistant_api_key", "COUNTERSIGN_ASSISTANT_API_KEY"),
        ("anthropic_api_key", "ANTHROPIC_API_KEY"),
    ],
)
def test_without_a_key_it_needs_nothing_is_started(settings, monkeypatch, capsys, missing, says):
    """Covers: M16-REQ-01c, ADR-0006"""

    def must_not_load():
        raise AssertionError("nothing may start without both keys")

    monkeypatch.setattr(assistant, "load_sdk", must_not_load)
    settings = dataclasses.replace(settings, **{missing: None})
    code = cli.main(["assistant"], settings=settings)
    _, err = capsys.readouterr()
    assert code == 2 and says in err


def test_without_the_sdk_it_says_how_to_install_it(settings, monkeypatch, capsys):
    """The SDK is optional: nothing else needs it.

    Covers: M16-REQ-01c, ADR-0006"""

    def not_installed():
        raise ImportError("No module named 'claude_agent_sdk'")

    monkeypatch.setattr(assistant, "load_sdk", not_installed)
    code = cli.main(["assistant"], settings=settings)
    _, err = capsys.readouterr()
    assert code == 2 and "requirements-assistant.txt" in err


@pytest.mark.parametrize("argv", [["--max-turns", "0"], ["--max-cost", "0"], ["--max-cost", "-1"]])
def test_a_bound_of_zero_is_refused(settings, monkeypatch, capsys, argv):
    """Covers: M16-REQ-03a"""
    sdk, seen = scripted(init(OURS), result())
    code, _, err = command(settings, *argv, sdk=sdk, monkeypatch=monkeypatch, capsys=capsys)
    assert code == 2 and "above zero" in err and seen == {}


def test_nothing_else_imports_the_sdk():
    """The system runs without it (ADR-0006): only ``load_sdk`` names it.

    Covers: M16-REQ-01c, ADR-0006"""
    from pathlib import Path

    source = Path(assistant.__file__).resolve().parent
    importers = [
        path.name
        for path in source.rglob("*.py")
        if "import claude_agent_sdk" in path.read_text(encoding="utf-8")
    ]
    assert importers == ["assistant.py"]


def test_the_dry_check_expects_exactly_the_tools_the_server_has(db, principals):
    """The free check against the real SDK compares the session's tools
    with a list; this keeps that list equal to the server's own.

    Covers: M16-REQ-07c"""
    from pathlib import Path

    from mcp import Client

    from countersign.connectors.mock import MockMailbox, MockTicketSystem
    from countersign.connectors.registry import Connectors
    from countersign.mcp.server import build_server

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import assistant_dry_check

    server = build_server(
        db_path=db.execute("PRAGMA database_list").fetchone()["file"],
        raw_key=principals["agent"].raw_key,
        connectors=Connectors(mailbox=MockMailbox(), tickets=MockTicketSystem()),
        extractor=HeuristicExtractor(),
    )

    async def names():
        async with Client(server) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    assert anyio.run(names) == assistant_dry_check.EXPECTED
