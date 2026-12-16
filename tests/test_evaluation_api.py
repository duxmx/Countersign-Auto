"""The Claude extractor measured through the Anthropic API.

No test here calls the API: the script is driven by a fake shaped like
the SDK client, and a recorded run is replayed from its saved answers.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import anthropic
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import evaluate_claude_api as api_run  # noqa: E402
import evaluate_claude_cli as cli  # noqa: E402

from countersign.extraction.evaluation import load_set  # noqa: E402
from countersign.extraction.llm import SYSTEM_PROMPT, LlmFacts  # noqa: E402

EVALUATION = ROOT / "evaluation"
RUNS = EVALUATION / "runs"
FIELDS = ("vendor_name", "vendor_website", "data_categories", "system_access", "hosting")

# file: (set_path, right per field, under-rated ids, over-rated ids)
HAIKU_FLOORS = {
    "emails-api-haiku.json": (
        "emails.json",
        (35, 37, 36, 41, 39),
        {"eval-05", "eval-18", "eval-33"},
        {"eval-21"},
    ),
    "emails-2-api-haiku.json": (
        "emails-2.json",
        (15, 15, 14, 20, 15),
        set(),
        {"eval-57"},
    ),
    "emails-3-api-haiku.json": (
        "emails-3.json",
        (18, 17, 12, 20, 16),
        set(),
        {"eval-65"},
    ),
}

EMAIL = {
    "sender": "a@pharma.example",
    "subject": "Zarvell Labs",
    "body": "Please onboard Zarvell Labs; they get patient data, read-only, on their SaaS.",
}
EXPECTED = {
    "vendor_name": "Zarvell Labs",
    "vendor_website": None,
    "data_categories": ["health"],
    "system_access": "read",
    "hosting": "vendor_cloud",
}
FACTS = {**EXPECTED, "service_summary": None}


class FakeApi:
    """``anthropic.Anthropic`` where the extractor uses it."""

    def __init__(self, *, stop_reason="end_turn", facts=FACTS, raises=None):
        self.calls = []
        self._stop_reason = stop_reason
        self._facts = facts
        self._raises = raises
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))

    def _parse(self, **kwargs):
        self.calls.append(kwargs)
        if self._raises is not None:
            raise self._raises
        return SimpleNamespace(
            parsed_output=None if self._facts is None else LlmFacts(**self._facts),
            stop_reason=self._stop_reason,
            model=kwargs["model"],
            stop_details=None,
            usage=SimpleNamespace(input_tokens=700, output_tokens=90),
        )


@pytest.fixture
def evaluation(tmp_path):
    """A copy of the layout the script reads: three one-email sets."""
    for index, name in enumerate(api_run.SETS):
        sample = {
            "id": f"t-{index}",
            "email": {**EMAIL, "subject": f"Zarvell Labs {index}"},
            "expected": EXPECTED,
        }
        (tmp_path / f"{name}.json").write_text(json.dumps({"emails": [sample]}), encoding="utf-8")
    return tmp_path


def run(evaluation, *argv, api=None):
    out = io.StringIO()
    status = api_run.main([*argv, "--evaluation", str(evaluation)], out=out, api=api)
    return status, out.getvalue()


def saved(evaluation, name="emails"):
    path = api_run.answers_path(name, evaluation / "runs")
    return json.loads(path.read_text(encoding="utf-8"))


def test_a_run_sends_the_products_request_on_the_cheapest_model(evaluation):
    """Covers: M12-REQ-03c, JD-P1"""
    fake = FakeApi()
    status, text = run(evaluation, "--run", api=fake)
    assert status == 0
    assert len(fake.calls) == 3
    call = fake.calls[0]
    assert call["model"] == "claude-haiku-5-5"
    assert call["system"] == SYSTEM_PROMPT
    assert call["output_format"] is LlmFacts
    assert "fallbacks" not in call
    assert "fell back to the rules: 0" in text
    assert "tokens in: 700, out: 90" in text


def test_a_run_saves_answers_that_replay_without_calling_anything(evaluation):
    """Covers: M12-REQ-03c"""
    run(evaluation, "--run", api=FakeApi())
    record = saved(evaluation)
    assert record["model"] == "claude-haiku-5-5"
    assert record["system_prompt"] == SYSTEM_PROMPT
    (answer,) = record["answers"].values()
    assert answer["structured_output"] == FACTS
    assert answer["usage"] == {"input_tokens": 700, "output_tokens": 90}

    status, text = run(evaluation)  # no api: a call would fail on None
    assert status == 0
    assert text.count("fell back to the rules: 0") == 3


def test_replay_with_nothing_saved_falls_back_and_calls_nothing(evaluation):
    """Covers: M12-REQ-03c"""
    status, text = run(evaluation)
    assert status == 0
    assert text.count("fell back to the rules: 1") == 3
    assert not (evaluation / "runs").exists()


def test_a_refusal_falls_back_to_the_rules_as_in_production(evaluation):
    """Covers: M3-REQ-03b, M3-REQ-04"""
    status, text = run(evaluation, "--run", api=FakeApi(stop_reason="refusal", facts=None))
    assert status == 0
    assert text.count("fell back to the rules: 1") == 3
    (answer,) = saved(evaluation)["answers"].values()
    assert answer["stop_reason"] == "refusal"


def test_when_every_call_fails_nothing_is_saved(evaluation):
    """A bad credential must not leave a file of errors behind.

    Covers: M12-REQ-03c"""
    error = anthropic.APIConnectionError(request=None)
    status, text = run(evaluation, "--run", api=FakeApi(raises=error))
    assert status == 1
    assert "nothing saved" in text
    assert not (evaluation / "runs").exists()


def test_a_failed_call_is_recorded_by_class_only_and_asked_again(evaluation):
    """The error text can quote the request, so only its class is kept.

    Covers: M12-REQ-03c"""
    run(evaluation, "--run", api=FakeApi())
    path = api_run.answers_path("emails", evaluation / "runs")
    record = json.loads(path.read_text(encoding="utf-8"))
    (user,) = record["answers"]
    record["answers"][user] = {"stop_reason": "error", "error": "APIConnectionError"}
    path.write_text(json.dumps(record), encoding="utf-8")

    again = FakeApi()
    status, _ = run(evaluation, "--run", api=again)
    assert status == 0
    assert len(again.calls) == 1  # only the failed one; the other sets are saved
    assert saved(evaluation)["answers"][user]["stop_reason"] == "end_turn"


def test_a_run_is_refused_into_answers_recorded_under_another_prompt(evaluation):
    """Covers: M12-REQ-03c"""
    path = api_run.answers_path("emails", evaluation / "runs")
    path.parent.mkdir()
    path.write_text(json.dumps({"system_prompt": "an older prompt", "answers": {}}))
    with pytest.raises(SystemExit):
        run(evaluation, "--run", api=FakeApi())


# --- Replay of the real Haiku API run ---


def _replay_haiku(name):
    set_file, *_ = HAIKU_FLOORS[name]
    samples = load_set(EVALUATION / set_file)
    record = json.loads((RUNS / name).read_text(encoding="utf-8"))
    client = cli.ClaudeCodeClient(
        answers=record["answers"], live=False, system_prompt=record["system_prompt"]
    )
    model = record.get("model", api_run.DEFAULT_MODEL)
    return cli.measure(samples, client, model)


@pytest.mark.parametrize("name", sorted(HAIKU_FLOORS))
def test_the_haiku_api_run_replays_to_its_figures(name):
    """Covers: M12-REQ-03c, JD-P1"""
    _, right, under, over = HAIKU_FLOORS[name]
    report, fell_back = _replay_haiku(name)
    assert fell_back == []
    assert tuple(report.correct(f) for f in FIELDS) == right
    assert {c.sample_id for c in report.under_rated} == under
    assert {c.sample_id for c in report.over_rated} == over


@pytest.mark.parametrize("name", sorted(HAIKU_FLOORS))
def test_the_haiku_api_run_scores_no_answer_below_its_label(name):
    """Covers: ADR-0007, JD-P1"""
    from countersign.risk.policy import DATA_POINTS

    report, _ = _replay_haiku(name)
    for m in report.misses:
        if m.field in ("data_categories", "system_access", "hosting"):
            expected_pts = (
                DATA_POINTS.get(m.expected, 0)
                if m.field != "data_categories"
                else max((DATA_POINTS.get(c, 0) for c in m.expected), default=0)
            )
            got_pts = (
                DATA_POINTS.get(m.got, 0)
                if m.field != "data_categories"
                else max((DATA_POINTS.get(c, 0) for c in m.got), default=0)
            )
            assert got_pts >= expected_pts, (
                f"{m.sample_id} {m.field}: label scores {expected_pts}, got scores {got_pts}"
            )
