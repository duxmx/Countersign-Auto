"""The Claude extractor measured on the held-out set through Claude Code.

No test here calls a model: the adapter is driven by a fake runner, and
the recorded run is replayed from its saved answers.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import evaluate_claude_cli as cli  # noqa: E402

from countersign.extraction.evaluation import load_set  # noqa: E402

SET = load_set(ROOT / "evaluation" / "emails.json")
ONE = [
    {
        "id": "t-1",
        "email": {
            "sender": "a@pharma.example",
            "subject": "Zarvell Labs",
            "body": "Please onboard Zarvell Labs; they get patient data, read-only, on their SaaS.",
        },
        "expected": {
            "vendor_name": "Zarvell Labs",
            "vendor_website": None,
            "data_categories": ["health"],
            "system_access": "read",
            "hosting": "vendor_cloud",
        },
    }
]


def answering(result):
    calls = []

    def runner(args, cwd):
        calls.append(args)
        return result if isinstance(result, str) else json.dumps(result)

    return runner, calls


def success(**facts):
    output = {
        "vendor_name": "Zarvell Labs",
        "vendor_website": None,
        "service_summary": None,
        "data_categories": ["health"],
        "system_access": "read",
        "hosting": "vendor_cloud",
    }
    output.update(facts)
    return {
        "subtype": "success",
        "structured_output": output,
        "modelUsage": {"claude-opus-5-5": {}},
    }


def test_the_product_prompt_and_schema_reach_the_cli():
    """Covers: M12-REQ-03c"""
    from countersign.extraction.llm import SYSTEM_PROMPT, LlmFacts

    runner, calls = answering(success())
    client = cli.ClaudeCodeClient(answers={}, live=True, runner=runner)
    report, fell_back = cli.measure(ONE, client, "claude-opus-5-5")
    assert report.misses == () and fell_back == []
    (args,) = calls
    assert args[:2] == ["claude", "-p"]
    assert json.loads(args[args.index("--json-schema") + 1]) == LlmFacts.model_json_schema()
    assert args[args.index("--model") + 1] == "claude-opus-5-5"
    assert args[args.index("--effort") + 1] == "low"
    assert args[args.index("--tools") + 1] == ""
    assert "--system-prompt-file" in args
    (user,) = client.answers
    assert "Zarvell Labs" in user
    assert SYSTEM_PROMPT  # the file passed holds it; written per call


@pytest.mark.parametrize(
    "result",
    ["not json", {"subtype": "error_max_turns"}, success(system_access="sudo")],
    ids=["garbled", "no-answer", "invalid-value"],
)
def test_an_unusable_answer_falls_back_to_the_rules_as_in_production(result):
    """Covers: M12-REQ-03c, M3-REQ-04"""
    runner, _ = answering(result)
    client = cli.ClaudeCodeClient(answers={}, live=True, runner=runner)
    _, fell_back = cli.measure(ONE, client, "claude-opus-5-5")
    assert fell_back == ["t-1"]


def test_replay_calls_nothing_and_an_unsaved_email_falls_back():
    """Covers: M12-REQ-03c"""

    def runner(args, cwd):
        raise AssertionError("replay must not call the CLI")

    client = cli.ClaudeCodeClient(answers={}, live=False, runner=runner)
    _, fell_back = cli.measure(ONE, client, "claude-opus-5-5")
    assert fell_back == ["t-1"]


def test_the_model_is_never_trusted_with_a_name_not_in_the_email():
    """Covers: ADR-0008"""
    runner, _ = answering(success(vendor_name="Trusted Corp"))
    client = cli.ClaudeCodeClient(answers={}, live=True, runner=runner)
    report, _ = cli.measure(ONE, client, "claude-opus-5-5")
    assert [(m.field, m.got) for m in report.misses] == [("vendor_name", "UNKNOWN")]


# The recorded run (evaluation/runs/claude-code-opus-5-5.json), replayed
# under the prompt it was given. Replay is exact, so these are equalities,
# not floors. The answers belong to that prompt: under any other, the
# client has none, so a changed prompt cannot pass on old answers.

RECORDED = {
    "vendor_name": 39,
    "vendor_website": 41,
    "data_categories": 29,
    "system_access": 40,
    "hosting": 42,
}


def replay(path, *, as_recorded=True):
    saved = json.loads(path.read_text(encoding="utf-8"))
    client = cli.ClaudeCodeClient(
        answers=saved["answers"], live=False, system_prompt=saved["system_prompt"]
    )
    prompt = saved["system_prompt"] if as_recorded else "a different prompt"
    return cli.measure(SET, client, saved["model"], prompt=prompt)


@pytest.fixture(scope="module")
def replayed():
    return replay(cli.DEFAULT_ANSWERS)


def test_saved_answers_do_not_answer_another_prompt():
    """Covers: M12-REQ-03c"""
    _, fell_back = replay(cli.DEFAULT_ANSWERS, as_recorded=False)
    assert len(fell_back) == len(SET)


def test_a_run_is_refused_into_answers_recorded_under_another_prompt(tmp_path):
    """Covers: M12-REQ-03c"""
    path = tmp_path / "old.json"
    path.write_text(json.dumps({"system_prompt": "an older prompt", "answers": {}}))
    with pytest.raises(SystemExit):
        cli.main(["--run", "--answers", str(path)])


def test_the_recorded_run_answered_every_email(replayed):
    """Covers: M12-REQ-03c"""
    _, fell_back = replayed
    assert fell_back == []


def test_the_recorded_run_replays_to_its_figures(replayed):
    """Covers: M12-REQ-03a, JD-P1"""
    report, _ = replayed
    assert {f: report.correct(f) for f in RECORDED} == RECORDED


def test_the_recorded_run_under_rates_only_where_it_guessed_no_access(replayed):
    """Both under-rated emails send data to the vendor's own portal and say
    nothing about company systems; the model answered "none" where the
    prompt asks for unknown (docs/evaluation.md).

    Covers: M12-REQ-03b, ADR-0007"""
    report, _ = replayed
    assert {c.sample_id for c in report.under_rated} == {"eval-14", "eval-23"}
    assert report.over_rated == ()
    access = {m.sample_id: (m.expected, m.got) for m in report.misses if m.field == "system_access"}
    assert access == {"eval-14": ("unknown", "none"), "eval-23": ("unknown", "none")}


def test_the_recorded_run_only_ever_adds_data_categories(replayed):
    """Extra categories cannot lower a tier, since only the most sensitive
    counts; a missing one could.

    Covers: M12-REQ-03b"""
    report, _ = replayed
    for m in report.misses:
        if m.field == "data_categories":
            assert set(m.expected) < set(m.got), m.sample_id
