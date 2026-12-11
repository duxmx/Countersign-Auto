import itertools

import pytest

from countersign.extraction import VendorFacts
from countersign.risk import Tier
from countersign.risk.policy import assess
from countersign.risk.questionnaire import BANK, CLARIFICATIONS, SECTIONS, build_questionnaire

PLAIN = VendorFacts(
    vendor_name="Tailspin Translations",
    vendor_website="tailspin.example",
    service_summary="Translates the public website.",
    data_categories=["public"],
    system_access="none",
    hosting="on_premises",
)


def ids(questionnaire):
    return {q.id for q in questionnaire.questions}


def test_low_tier_does_not_get_every_question():
    """The previous prototype's bug: LOW got the whole bank.

    Covers: M4-REQ-05a
    """
    low = build_questionnaire(PLAIN, Tier.LOW)
    assert len(low.questions) < len(BANK) / 2
    core = {q.id for q in BANK if q.min_tier is Tier.LOW}
    assert core <= ids(low)
    assert all(q.section in {"core", "hosting"} for q in low.questions)


@pytest.mark.parametrize(
    "facts",
    [PLAIN, VendorFacts(), VendorFacts(data_categories=["health"], system_access="admin")],
    ids=["plain", "vague", "health-admin"],
)
def test_each_tier_asks_strictly_more(facts):
    """Covers: M4-REQ-05b"""
    sets = [ids(build_questionnaire(facts, t)) for t in Tier]
    for lower, higher in itertools.pairwise(sets):
        assert lower < higher


def test_facts_trigger_targeted_questions():
    """Covers: M4-REQ-05c"""
    facts = VendorFacts(
        vendor_name="X",
        data_categories=["health", "personal"],
        system_access="admin",
        hosting="vendor_cloud",
    )
    got = ids(build_questionnaire(facts, Tier.LOW))
    assert {"D01", "D02", "X01", "X02", "H01"} <= got
    assert "H02" not in got


def test_triggers_are_independent_of_the_tier():
    """A LOW vendor that handles personal data is still asked about it.

    Covers: M4-REQ-05c
    """
    facts = VendorFacts(
        **{**PLAIN.model_dump(exclude={"missing"}), "data_categories": ["personal"]}
    )
    assert "D02" in ids(build_questionnaire(facts, Tier.LOW))


def test_every_missing_field_gets_a_clarifying_question():
    """Covers: M4-REQ-05d, ADR-0007"""
    vague = VendorFacts()
    clarifying = build_questionnaire(vague, Tier.LOW).for_audience("requester")
    assert len(clarifying) == len(vague.missing) == len(CLARIFICATIONS)
    assert {q.text for q in clarifying} == set(CLARIFICATIONS.values())


def test_complete_request_needs_no_clarification():
    """Covers: M4-REQ-05d"""
    assert build_questionnaire(PLAIN, Tier.HIGH).for_audience("requester") == ()


def test_no_duplicates_and_stable_order():
    """Covers: M4-REQ-05e"""
    q = build_questionnaire(VendorFacts(data_categories=["health"]), Tier.CRITICAL)
    all_ids = [x.id for x in q.questions]
    assert len(all_ids) == len(set(all_ids))
    keys = [(SECTIONS.index(x.section), x.id) for x in q.questions]
    assert keys == sorted(keys)
    assert build_questionnaire(VendorFacts(data_categories=["health"]), Tier.CRITICAL) == q


def test_every_question_says_why_it_was_asked():
    """Covers: M4-REQ-05"""
    q = build_questionnaire(VendorFacts(), Tier.CRITICAL)
    assert all(item.reason for item in q.questions)


def test_bank_ids_are_unique():
    """Covers: M4-REQ-05e"""
    assert len({q.id for q in BANK}) == len(BANK)


def test_questionnaire_follows_the_assessed_tier():
    """Covers: M4-REQ-05"""
    facts = VendorFacts(vendor_name="X", data_categories=["health"], system_access="read")
    tier = assess(facts).tier
    assert build_questionnaire(facts, tier).tier is tier
