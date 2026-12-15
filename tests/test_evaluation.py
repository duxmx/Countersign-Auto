"""The held-out evaluation set and the evaluation that reads it (M12)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from countersign.demo import load_samples
from countersign.extraction import UNKNOWN
from countersign.extraction.email import EmailText
from countersign.extraction.evaluation import FIELDS, evaluate, load_set
from countersign.extraction.facts import Extraction, VendorFacts
from countersign.extraction.grounding import enforce_vendor_grounding
from countersign.extraction.llm import LlmExtractor, LlmFacts
from countersign.risk import Tier

SET_PATH = Path(__file__).resolve().parents[1] / "evaluation" / "emails.json"
SET = load_set(SET_PATH)
# The second batch, written to measure a prompt change (docs/evaluation.md).
SET_2 = load_set(SET_PATH.with_name("emails-2.json"))
# The third batch, written to measure a change to the rules (docs/evaluation.md).
SET_3 = load_set(SET_PATH.with_name("emails-3.json"))
EVERY = SET + SET_2 + SET_3


class Answers:
    """A stand-in extractor that answers each email from a table, keyed by
    subject, so a test chooses exactly what is extracted."""

    name = "heuristic"

    def __init__(self, answers):
        self.answers = answers

    def extract(self, email: EmailText) -> Extraction:
        facts = VendorFacts.model_validate(self.answers[email.subject])
        return Extraction(facts=facts, extractor="heuristic")


def sample(n, body, **expected):
    labels = {
        "vendor_name": UNKNOWN,
        "vendor_website": None,
        "data_categories": ["unknown"],
        "system_access": "unknown",
        "hosting": "unknown",
    }
    labels.update(expected)
    return {
        "id": f"t-{n}",
        "email": {"sender": "a@pharma.example", "subject": f"s{n}", "body": body},
        "expected": labels,
    }


# The evaluation itself


def test_an_extractor_that_matches_every_label_scores_full_marks():
    """Covers: M12-REQ-03a, M12-REQ-03b"""
    samples = [
        sample(
            1,
            "Onboard Zarvell Labs for patient data.",
            vendor_name="Zarvell Labs",
            data_categories=["health"],
        ),
        sample(2, "A tool, read access.", system_access="read"),
    ]
    report = evaluate(Answers({s["email"]["subject"]: s["expected"] for s in samples}), samples)
    assert report.total == 2
    assert report.misses == ()
    assert all(report.correct(f) == 2 for f in FIELDS)
    assert report.under_rated == report.over_rated == ()


def test_health_data_missed_is_an_under_rated_request():
    """Read as unknown, health data scores 30 and a missing field instead of
    50: here 61 (HIGH) becomes 44 (MEDIUM). The tier comparison is what
    makes that visible.

    Covers: M12-REQ-03b, ADR-0007"""
    s = sample(
        1,
        "Onboard Zarvell Labs on our servers for trial participants' bloodwork; no access.",
        vendor_name="Zarvell Labs",
        data_categories=["health"],
        system_access="none",
        hosting="on_premises",
    )
    missed = {**s["expected"], "data_categories": ["unknown"]}
    report = evaluate(Answers({"s1": missed}), [s])
    (miss,) = report.misses
    assert (miss.sample_id, miss.field) == ("t-1", "data_categories")
    (change,) = report.under_rated
    assert (change.labelled, change.extracted) == (Tier.HIGH, Tier.MEDIUM)
    assert report.over_rated == ()


def test_reading_more_risk_than_labelled_is_over_rated_not_under():
    """Covers: M12-REQ-03b"""
    s = sample(
        1,
        "Zarvell Labs, public data, no access.",
        vendor_name="Zarvell Labs",
        data_categories=["public"],
        system_access="none",
    )
    report = evaluate(Answers({"s1": {**s["expected"], "system_access": "admin"}}), [s])
    assert [c.sample_id for c in report.over_rated] == ["t-1"]
    assert report.under_rated == ()


def test_a_miss_scored_below_its_label_is_counted_when_the_tier_hides_it():
    """Health read as unknown, with the vendor's name missed too: the
    unnamed vendor's 10 points keep it CRITICAL (95 labelled, 85
    extracted), so the tier says nothing, and the data miss is still
    counted.

    Covers: M12-REQ-03b, ADR-0007"""
    s = sample(
        1,
        "Onboard Zarvell Labs for patient records, with admin access, hosted.",
        vendor_name="Zarvell Labs",
        data_categories=["health"],
        system_access="admin",
        hosting="vendor_cloud",
    )
    missed = {**s["expected"], "vendor_name": UNKNOWN, "data_categories": ["unknown"]}
    report = evaluate(Answers({"s1": missed}), [s])
    assert report.under_rated == ()
    (miss,) = report.under_scored
    assert (miss.sample_id, miss.field) == ("t-1", "data_categories")


def test_misses_scored_the_same_or_higher_are_not_under_scored():
    """Write and unknown access score the same; personal read as health
    scores higher; a website scores nothing. All misses, none under-scored.

    Covers: M12-REQ-03b"""
    s = sample(
        1,
        "Zarvell Labs (zarvell.example), names, write access.",
        vendor_name="Zarvell Labs",
        vendor_website="zarvell.example",
        data_categories=["personal"],
        system_access="write",
    )
    answer = {
        **s["expected"],
        "vendor_website": None,
        "data_categories": ["health"],
        "system_access": "unknown",
    }
    report = evaluate(Answers({"s1": answer}), [s])
    assert len(report.misses) == 3
    assert report.under_scored == ()


def test_only_the_most_sensitive_category_decides_the_score():
    """Missing a lesser category beside the top one costs no points.

    Covers: M12-REQ-03b"""
    s = sample(
        1,
        "Zarvell Labs gets patient records and staff names.",
        vendor_name="Zarvell Labs",
        data_categories=["health", "personal"],
    )
    answer = {**s["expected"], "data_categories": ["health"]}
    report = evaluate(Answers({"s1": answer}), [s])
    assert len(report.misses) == 1
    assert report.under_scored == ()


def test_names_and_domains_ignore_case_and_categories_ignore_order():
    """Covers: M12-REQ-03a"""
    s = sample(
        1,
        "onboard zarvell labs (Zarvell.example), names and patient data",
        vendor_name="zarvell labs",
        vendor_website="zarvell.example",
        data_categories=["personal", "health"],
    )
    answer = {
        **s["expected"],
        "vendor_name": "Zarvell Labs",
        "vendor_website": "Zarvell.example",
        "data_categories": ["health", "personal"],
    }
    assert evaluate(Answers({"s1": answer}), [s]).misses == ()


def test_an_invented_vendor_name_is_grounded_before_it_is_scored():
    """The evaluation measures what production would store: a name not in
    the email becomes UNKNOWN (ADR-0008).

    Covers: M12-REQ-03a, ADR-0008"""
    s = sample(1, "Can we get an analytics tool approved?")
    report = evaluate(Answers({"s1": {**s["expected"], "vendor_name": "Trusted Corp"}}), [s])
    assert report.misses == ()


def test_the_claude_extractor_can_be_evaluated_without_a_call():
    """The set is not run through the live model (no paid calls); this
    shows the evaluation takes it, with a stubbed client.

    Covers: M12-REQ-03c"""
    s = sample(
        1,
        "Onboard Zarvell Labs for patient data.",
        vendor_name="Zarvell Labs",
        data_categories=["health"],
    )
    parsed = LlmFacts(
        vendor_name="Zarvell Labs",
        vendor_website=None,
        service_summary=None,
        data_categories=["health"],
        system_access="unknown",
        hosting="unknown",
    )
    response = SimpleNamespace(
        parsed_output=parsed, stop_reason="end_turn", model="claude-opus-5-5", stop_details=None
    )
    client = SimpleNamespace(
        beta=SimpleNamespace(messages=SimpleNamespace(parse=lambda **kw: response))
    )
    report = evaluate(LlmExtractor(client), [s])
    assert report.misses == () and report.under_rated == ()


def test_the_demo_samples_load_in_the_same_shape():
    """Covers: M12-REQ-03a"""
    demo = load_samples()
    assert all({"id", "email", "expected"} <= set(s) for s in demo)


# The set


def test_the_set_is_big_enough_and_apart_from_the_demo():
    """Covers: M12-REQ-01a"""
    assert len(SET) >= 40
    ids = [s["id"] for s in SET]
    assert len(set(ids)) == len(ids)
    assert len({s["email"]["message_id"] for s in SET}) == len(SET)
    demo_ids = {s["email"]["message_id"] for s in load_samples()}
    demo_bodies = {s["email"]["body"] for s in load_samples()}
    assert not demo_ids & {s["email"]["message_id"] for s in SET}
    assert not demo_bodies & {s["email"]["body"] for s in SET}


def test_the_second_batch_is_apart_from_the_first_and_the_demo():
    """Covers: M12-REQ-01a"""
    assert len(SET_2) >= 20
    ids = [s["id"] for s in EVERY]
    assert len(set(ids)) == len(ids)
    earlier = {s["email"]["body"] for s in SET + load_samples()}
    assert not earlier & {s["email"]["body"] for s in SET_2}
    names = {s["expected"]["vendor_name"].casefold() for s in SET} - {UNKNOWN.casefold()}
    assert not names & {s["expected"]["vendor_name"].casefold() for s in SET_2}


def test_the_third_batch_is_apart_from_everything_before_it():
    """Covers: M12-REQ-01a"""
    assert len(SET_3) >= 20
    earlier = SET + SET_2
    assert not {s["email"]["body"] for s in earlier + load_samples()} & {
        s["email"]["body"] for s in SET_3
    }
    names = {s["expected"]["vendor_name"].casefold() for s in earlier} - {UNKNOWN.casefold()}
    assert not names & {s["expected"]["vendor_name"].casefold() for s in SET_3}
    assert len({s["email"]["message_id"] for s in EVERY}) == len(EVERY)


def test_every_domain_in_the_set_is_reserved():
    """Covers: M12-REQ-01a"""
    for s in EVERY:
        e = s["email"]
        text = " ".join((e["sender"], e["subject"], e["body"]))
        for host in re.findall(
            r"@([\w.-]+)|(?:https?://)?((?:[\w-]+\.)+[a-z]{2,})(?=[/\s).,;:]|$)", text
        ):
            domain = (host[0] or host[1]).rstrip(".").lower()
            assert domain.endswith(".example"), (s["id"], domain)


@pytest.mark.parametrize("s", EVERY, ids=[s["id"] for s in EVERY])
def test_every_label_is_valid_and_its_vendor_is_in_the_email(s):
    """A label the schema rejects, or a vendor name grounding would refuse,
    is a labelling error.

    Covers: M12-REQ-01b, ADR-0008"""
    assert set(s["expected"]) == set(FIELDS)
    facts = VendorFacts.model_validate(s["expected"])
    e = s["email"]
    text = EmailText(sender=e["sender"], subject=e["subject"], body=e["body"]).text
    assert enforce_vendor_grounding(facts, text)[1] is None
    if facts.vendor_website:
        assert facts.vendor_website in text.lower()


def test_the_set_covers_what_the_guide_asks_for():
    """Covers: M12-REQ-01c"""
    labels = [s["expected"] for s in SET]

    def count(field, value):
        if field == "data_categories":
            return sum(value in label[field] for label in labels)
        return sum(label[field] == value for label in labels)

    for field, values in (
        (
            "data_categories",
            ("health", "personal", "confidential", "internal", "public", "unknown"),
        ),
        ("system_access", ("none", "read", "write", "admin", "unknown")),
        ("hosting", ("vendor_cloud", "on_premises", "unknown")),
    ):
        for value in values:
            assert count(field, value) >= 4, (field, value)
    assert count("vendor_name", UNKNOWN) >= 5
    assert sum(len(label["data_categories"]) > 1 for label in labels) >= 4


# The rules extractor on each batch (M12-T04). The figures are floors and
# ceilings: a change that does worse on any field, under-rates an email not
# listed, or scores more answers below their labels, fails. A change that
# does better should tighten them in the same commit. A batch the rules
# were changed because of is no longer held out for them
# (docs/evaluation.md).


@dataclass(frozen=True)
class RulesRecord:
    batch: list
    # right per field, in FIELDS order
    right: tuple[int, ...]
    under_rated: frozenset[str]
    # answers the policy scores below their label, at most
    under_scored: int


RULES_RECORDED = {
    # Changed because of the first two batches, which are no longer held
    # out for the rules; first measured at (11, 34, 7, 18, 25), with
    # eval-08 also under-rated and 28 answers scored below their labels.
    "emails": RulesRecord(SET, (11, 34, 19, 26, 25), frozenset({"eval-18", "eval-33"}), 7),
    # First measured at (3, 17, 4, 9, 11), under-rating eval-47, eval-49,
    # eval-53 and eval-60, with 13 answers scored below their labels.
    "emails-2": RulesRecord(SET_2, (3, 17, 10, 11, 11), frozenset(), 1),
    # Held out: written and recorded at (2, 14, 7, 5, 8) with 13 answers
    # scored below their labels before the rules changed.
    "emails-3": RulesRecord(SET_3, (2, 14, 10, 9, 8), frozenset(), 7),
}


@pytest.fixture(scope="module", params=list(RULES_RECORDED))
def rules_run(request):
    from countersign.extraction.heuristic import HeuristicExtractor

    record = RULES_RECORDED[request.param]
    return record, evaluate(HeuristicExtractor(), record.batch)


def test_the_rules_do_no_worse_than_recorded(rules_run):
    """Covers: M12-REQ-04a"""
    record, report = rules_run
    for field, floor in zip(FIELDS, record.right, strict=True):
        assert report.correct(field) >= floor, field


def test_the_rules_under_rate_no_email_beyond_those_recorded(rules_run):
    """Covers: M12-REQ-04a, ADR-0007"""
    record, report = rules_run
    assert {c.sample_id for c in report.under_rated} <= record.under_rated


def test_the_rules_score_no_more_answers_below_their_labels(rules_run):
    """Covers: M12-REQ-04a, ADR-0007"""
    record, report = rules_run
    assert len(report.under_scored) <= record.under_scored


def test_every_vendor_name_returned_appears_in_its_email():
    """Covers: M12-REQ-04b, ADR-0008"""
    from countersign.extraction.heuristic import HeuristicExtractor
    from countersign.extraction.pipeline import extract_email

    for s in EVERY:
        e = s["email"]
        email = EmailText(sender=e["sender"], subject=e["subject"], body=e["body"])
        facts = extract_email(HeuristicExtractor(), email).facts
        assert enforce_vendor_grounding(facts, email.text)[1] is None, s["id"]


def test_the_script_reports_the_demo_set_as_all_right():
    """The demo's twelve were written with the rules, so they match every
    label (M3-REQ-07b); the script says so in the same report.

    Covers: M12-REQ-03a"""
    import io
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import evaluate_extraction

    demo = Path(__file__).resolve().parents[1] / "src/countersign/demo/sample_emails.json"
    out = io.StringIO()
    assert evaluate_extraction.main(["--set", str(demo)], out=out) == 0
    text = out.getvalue()
    assert "12 emails" in text
    assert text.count("100%") == len(FIELDS)
    assert "0 under-rated, 0 over-rated" in text
    assert "misses" not in text


def test_a_field_left_out_of_a_label_is_not_counted_and_the_tier_is_not_compared():
    """Covers: M12-REQ-03a"""
    s = sample(1, "Onboard Zarvell Labs.", vendor_name="Zarvell Labs")
    del s["expected"]["hosting"]
    report = evaluate(
        Answers({"s1": {"vendor_name": "Zarvell Labs", "hosting": "on_premises"}}), [s]
    )
    assert report.labelled["hosting"] == 0 and report.labelled["vendor_name"] == 1
    assert report.misses == ()
    assert report.tiers_compared == 0
