import json
from pathlib import Path

import pytest

from countersign.extraction import UNKNOWN, DataCategory, SystemAccess
from countersign.extraction.email import EmailText
from countersign.extraction.heuristic import HeuristicExtractor

SAMPLES = json.loads(
    (Path(__file__).parent / "data" / "sample_emails.json").read_text(encoding="utf-8")
)["emails"]


def _email(sample):
    e = sample["email"]
    return EmailText(sender=e["sender"], subject=e["subject"], body=e["body"])


def test_sample_set_is_big_enough_and_varied():
    """Covers: M3-REQ-07a"""
    assert len(SAMPLES) >= 10
    labels = [s["expected"] for s in SAMPLES]
    categories = {c for label in labels for c in label.get("data_categories", [])}
    access = {label.get("system_access") for label in labels} - {None}
    assert categories >= {c.value for c in DataCategory}
    assert access >= {a.value for a in SystemAccess}
    assert any(label.get("vendor_name") == UNKNOWN for label in labels)


@pytest.mark.parametrize("sample", SAMPLES, ids=[s["id"] for s in SAMPLES])
def test_heuristic_matches_every_label(sample):
    """Covers: M3-REQ-07b, M3-REQ-02, JD-R1"""
    facts = HeuristicExtractor().extract(_email(sample)).facts
    got = facts.model_dump(mode="json")
    for field, expected in sample["expected"].items():
        actual = got[field]
        if field == "data_categories":
            actual, expected = sorted(actual), sorted(expected)
        assert actual == expected, field


def test_negation_stays_in_its_sentence():
    """Covers: M3-REQ-02b"""
    email = EmailText(
        sender="a@pharma.example",
        subject="s",
        body="We will not share patient data. Personal data will be shared.",
    )
    facts = HeuristicExtractor().extract(email).facts
    assert facts.data_categories == (DataCategory.PERSONAL,)


def test_negation_after_the_keyword_does_not_cancel_it():
    """Only a negation before the keyword counts: 'patient data, not PII'.

    Covers: M3-REQ-02b
    """
    email = EmailText(
        sender="a@pharma.example", subject="s", body="They receive patient data, not PII."
    )
    facts = HeuristicExtractor().extract(email).facts
    assert facts.data_categories == (DataCategory.HEALTH,)


def test_same_input_same_output():
    """Covers: M3-REQ-02a"""
    email = _email(SAMPLES[0])
    runs = {HeuristicExtractor().extract(email).model_dump_json() for _ in range(5)}
    assert len(runs) == 1


def test_named_vendor_gets_a_summary():
    """Covers: M3-REQ-01a"""
    facts = HeuristicExtractor().extract(_email(SAMPLES[0])).facts
    assert facts.service_summary is not None
    assert "Acme Labs" in facts.service_summary


def test_conflicting_hosting_is_unknown():
    """Covers: M3-REQ-01b, ADR-0007"""
    email = EmailText(
        sender="a@pharma.example",
        subject="s",
        body="It is a SaaS product. It also runs on-premises on our servers.",
    )
    assert HeuristicExtractor().extract(email).facts.hosting.value == "unknown"
