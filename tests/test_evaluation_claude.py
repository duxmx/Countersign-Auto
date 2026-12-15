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
SET_2 = load_set(ROOT / "evaluation" / "emails-2.json")
SET_3 = load_set(ROOT / "evaluation" / "emails-3.json")
RUNS = ROOT / "evaluation" / "runs"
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


# The recorded runs (evaluation/runs/), replayed. Replay is exact, so these
# are equalities, not floors. Saved answers belong to the prompt they were
# given; the runs made with today's prompt are replayed under the live
# prompt, so editing the prompt fails them until the runs are made again.

FIELDS = ("vendor_name", "vendor_website", "data_categories", "system_access", "hosting")

# file: (set, today's prompt?, right per field, under-rated, over-rated)
RUNS_RECORDED = {
    "emails-prompt-1.json": (SET, False, (39, 41, 29, 40, 42), {"eval-14", "eval-23"}, set()),
    "emails-2-prompt-1.json": (
        SET_2,
        False,
        (16, 18, 10, 16, 19),
        {"eval-43", "eval-48", "eval-52", "eval-60"},
        set(),
    ),
    "emails-prompt-2.json": (SET, True, (39, 40, 32, 42, 42), set(), set()),
    "emails-2-prompt-2.json": (SET_2, True, (16, 18, 11, 20, 20), set(), {"eval-46"}),
    # Run after the rules change, on the batch written to measure it.
    "emails-3-prompt-2.json": (SET_3, True, (19, 19, 11, 20, 20), {"eval-78"}, set()),
}

# Runs where the model left out the most sensitive labelled data category.
TOP_CATEGORY_DROPPED = {"emails-3-prompt-2.json": {"eval-78"}}


def replay(name, *, as_recorded=True, prompt=None):
    samples, *_ = RUNS_RECORDED[name]
    saved = json.loads((RUNS / name).read_text(encoding="utf-8"))
    client = cli.ClaudeCodeClient(
        answers=saved["answers"], live=False, system_prompt=saved["system_prompt"]
    )
    if prompt is None and as_recorded:
        prompt = saved["system_prompt"]
    return cli.measure(samples, client, saved["model"], prompt=prompt)


@pytest.mark.parametrize("name", sorted(RUNS_RECORDED))
def test_each_recorded_run_replays_to_its_figures(name):
    """Covers: M12-REQ-03a, M12-REQ-03b, JD-P1"""
    _, today, right, under, over = RUNS_RECORDED[name]
    report, fell_back = replay(name, as_recorded=not today)
    assert fell_back == []
    assert tuple(report.correct(f) for f in FIELDS) == right
    assert {c.sample_id for c in report.under_rated} == under
    assert {c.sample_id for c in report.over_rated} == over


def test_saved_answers_do_not_answer_another_prompt():
    """Covers: M12-REQ-03c"""
    _, fell_back = replay("emails-prompt-1.json", prompt="a different prompt")
    assert len(fell_back) == len(SET)


def test_the_first_prompts_answers_do_not_pass_for_todays():
    """The prompt changed after the first run; its answers are not today's.

    Covers: M12-REQ-03c"""
    _, fell_back = replay("emails-prompt-1.json", as_recorded=False)
    assert len(fell_back) == len(SET)


def test_a_run_is_refused_into_answers_recorded_under_another_prompt(tmp_path):
    """Covers: M12-REQ-03c"""
    path = tmp_path / "old.json"
    path.write_text(json.dumps({"system_prompt": "an older prompt", "answers": {}}))
    with pytest.raises(SystemExit):
        cli.main(["--run", "--answers", str(path)])


def test_the_first_prompt_under_rated_only_where_it_guessed_no_access():
    """Both under-rated emails in the first set send data to the vendor's
    own portal and say nothing about company systems; the model answered
    "none" where the prompt asks for unknown (docs/evaluation.md).

    Covers: M12-REQ-03b, ADR-0007"""
    report, _ = replay("emails-prompt-1.json")
    access = {m.sample_id: (m.expected, m.got) for m in report.misses if m.field == "system_access"}
    assert access == {"eval-14": ("unknown", "none"), "eval-23": ("unknown", "none")}


def test_on_the_second_batch_the_new_prompt_no_longer_guesses_no_access():
    """The five emails that send data to the vendor's platform and are
    silent on company systems: "none" on four before the change, on none
    after it.

    Covers: ADR-0007, JD-P1"""
    silent = {"eval-43", "eval-46", "eval-48", "eval-50", "eval-52"}
    assert all(s["expected"]["system_access"] == "unknown" for s in SET_2 if s["id"] in silent)

    def guessed(report):
        return {
            m.sample_id
            for m in report.misses
            if m.field == "system_access" and m.got == "none" and m.sample_id in silent
        }

    before, _ = replay("emails-2-prompt-1.json")
    after, _ = replay("emails-2-prompt-2.json", as_recorded=False)
    assert guessed(before) == {"eval-43", "eval-46", "eval-48", "eval-52"}
    assert guessed(after) == set()


@pytest.mark.parametrize("name", sorted(RUNS_RECORDED))
def test_the_model_drops_the_top_data_category_only_where_recorded(name):
    """Extra categories cannot lower a tier, since only the most sensitive
    counts. A miss that drops the most sensitive labelled category can, and
    the third batch has one: eval-78's line recipes and packaging
    specifications, labelled confidential, read as internal only. Any other
    fails.

    Covers: M12-REQ-03b"""
    from countersign.risk.policy import DATA_POINTS

    report, _ = replay(name, as_recorded=not RUNS_RECORDED[name][1])
    dropped = set()
    for m in report.misses:
        if m.field == "data_categories":
            top = max(DATA_POINTS[c] for c in m.expected)
            if max(DATA_POINTS[c] for c in m.got) < top:
                dropped.add(m.sample_id)
    assert dropped == TOP_CATEGORY_DROPPED.get(name, set())
