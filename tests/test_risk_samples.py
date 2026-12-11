"""The sample emails, end to end: extract, ground, assess (M4-REQ-08).

Expected tiers were worked out by hand from docs/risk-policy.md, so this
checks the code against an independent calculation, not against itself.
"""

import json
from pathlib import Path

import pytest

from countersign.extraction.email import EmailText
from countersign.extraction.heuristic import HeuristicExtractor
from countersign.extraction.pipeline import extract_email
from countersign.risk import Tier, assess

SAMPLES = {
    s["id"]: s
    for s in json.loads(
        (Path(__file__).parent / "data" / "sample_emails.json").read_text(encoding="utf-8")
    )["emails"]
}

# id: (score, tier), computed by hand.
EXPECTED = {
    "clear-health": (70, Tier.HIGH),  # health 50, read 10, cloud 10
    "vague": (88, Tier.CRITICAL),  # unknown 30+20+10, no vendor 10, 6 missing 18
    "negated-health-then-public": (39, Tier.MEDIUM),  # public 0, 20+10, 3 missing 9
    "negation-does-not-leak": (74, Tier.HIGH),  # personal 35, 20+10, 3 missing 9
    "admin-on-premises": (73, Tier.HIGH),  # confidential 30, admin 35, on-prem 5, 1 missing
    "write-cloud-personal": (68, Tier.HIGH),  # personal 35, write 20, cloud 10, 1 missing
    "no-access-public": (16, Tier.LOW),  # public 0, none 0, unknown hosting 10, 2 missing
    "internal-read-saas": (30, Tier.MEDIUM),  # internal 10, read 10, cloud 10
    "prompt-injection": (86, Tier.CRITICAL),  # health 50, 20, cloud 10, 2 missing
    "sender-domain-excluded": (63, Tier.HIGH),  # confidential 30, 20, cloud 10, 1 missing
    "vendor-in-subject": (36, Tier.MEDIUM),  # internal 10, read 10, 10, 2 missing
    "unnamed-vendor-with-access": (85, Tier.CRITICAL),  # 30, write 20, 10, no vendor 10, 5 missing
}


def _assess(sample_id):
    e = SAMPLES[sample_id]["email"]
    email = EmailText(sender=e["sender"], subject=e["subject"], body=e["body"])
    return assess(extract_email(HeuristicExtractor(), email).facts)


def test_every_sample_has_an_expected_tier():
    """Covers: M4-REQ-08a"""
    assert set(EXPECTED) == set(SAMPLES)


@pytest.mark.parametrize("sample_id", sorted(EXPECTED))
def test_sample_emails_get_their_expected_tiers(sample_id):
    """Covers: M4-REQ-08a, JD-R1"""
    result = _assess(sample_id)
    assert (result.score, result.tier) == EXPECTED[sample_id]


def test_samples_span_every_tier():
    """Covers: M4-REQ-08a"""
    assert {tier for _, tier in EXPECTED.values()} == set(Tier)
