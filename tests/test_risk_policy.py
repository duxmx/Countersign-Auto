import pytest

from countersign.extraction import DataCategory, Hosting, SystemAccess, VendorFacts
from countersign.risk import POLICY_VERSION, Tier, assess
from countersign.risk.policy import (
    ACCESS_POINTS,
    DATA_POINTS,
    HOSTING_POINTS,
    TIER_THRESHOLDS,
    tier_for_score,
)

COMPLETE = {
    "vendor_name": "Acme Labs",
    "vendor_website": "acmelabs.example",
    "service_summary": "Runs assays.",
}


def facts(**overrides):
    values = {
        **COMPLETE,
        "data_categories": ["internal"],
        "system_access": "read",
        "hosting": "vendor_cloud",
    }
    values.update(overrides)
    return VendorFacts(**values)


def test_same_facts_same_assessment():
    """Covers: M4-REQ-01a, ADR-0005"""
    f = facts(data_categories=["health"])
    assert len({assess(f).model_dump_json() for _ in range(5)}) == 1


def test_assessment_records_the_policy_version():
    """Covers: M4-REQ-06a"""
    assert assess(facts()).policy_version == POLICY_VERSION


def test_rationale_names_every_contributing_signal():
    """Every point is explained, and the explanation adds up.

    Covers: M4-REQ-02a, M4-REQ-02b, ADR-0005
    """
    f = VendorFacts(data_categories=["health"], system_access="write")
    result = assess(f)
    names = {s.name for s in result.signals}
    assert names == {"data", "system_access", "hosting", "vendor_identified", "incomplete_intake"}
    assert sum(s.points for s in result.signals) == result.score
    assert all(s.points > 0 and s.reason for s in result.signals)


def test_zero_point_signals_are_left_out():
    """Covers: M4-REQ-02a"""
    result = assess(facts(data_categories=["public"], system_access="none"))
    assert {s.name for s in result.signals} == {"hosting"}


def test_unknown_classification_scores_above_public():
    """Covers: M4-REQ-03a, ADR-0007"""
    assert DATA_POINTS[DataCategory.UNKNOWN] > DATA_POINTS[DataCategory.PUBLIC]
    assert DATA_POINTS[DataCategory.UNKNOWN] > DATA_POINTS[DataCategory.INTERNAL]
    unknown = assess(facts(data_categories=["unknown"]))
    public = assess(facts(data_categories=["public"]))
    assert unknown.score > public.score


def test_unknown_access_and_hosting_are_not_scored_as_safe():
    """Covers: M4-REQ-03b, ADR-0007"""
    assert ACCESS_POINTS[SystemAccess.UNKNOWN] > ACCESS_POINTS[SystemAccess.READ]
    assert ACCESS_POINTS[SystemAccess.UNKNOWN] > ACCESS_POINTS[SystemAccess.NONE]
    assert HOSTING_POINTS[Hosting.UNKNOWN] >= max(
        HOSTING_POINTS[Hosting.ON_PREMISES], HOSTING_POINTS[Hosting.VENDOR_CLOUD]
    )


@pytest.mark.parametrize("field", ["vendor_website", "service_summary"])
def test_incomplete_intake_raises_score(field):
    """Dropping a field never lowers the score.

    Covers: M4-REQ-03c, ADR-0007
    """
    complete = assess(facts())
    incomplete = assess(facts(**{field: None}))
    assert incomplete.score > complete.score


def test_unnamed_vendor_raises_score():
    """Covers: M4-REQ-03c, ADR-0007"""
    assert assess(facts(vendor_name="")).score > assess(facts()).score


def test_most_sensitive_category_counts():
    """Adding harmless categories never lowers a score, nor inflates it.

    Covers: M4-REQ-01
    """
    health = assess(facts(data_categories=["health"]))
    mixed = assess(facts(data_categories=["health", "public", "internal"]))
    assert mixed.score == health.score


@pytest.mark.parametrize(
    ("score", "tier"),
    [
        (0, Tier.LOW),
        (24, Tier.LOW),
        (25, Tier.MEDIUM),
        (49, Tier.MEDIUM),
        (50, Tier.HIGH),
        (79, Tier.HIGH),
        (80, Tier.CRITICAL),
        (200, Tier.CRITICAL),
    ],
)
def test_tier_boundaries(score, tier):
    """Covers: M4-REQ-04a"""
    assert tier_for_score(score) is tier


def test_thresholds_rise_with_the_tier():
    """Covers: M4-REQ-04a"""
    values = [TIER_THRESHOLDS[t] for t in (Tier.MEDIUM, Tier.HIGH, Tier.CRITICAL)]
    assert values == sorted(values) and len(set(values)) == 3


def test_admin_access_is_at_least_high():
    """Public data, on premises, admin: a low score, raised by the floor.

    Covers: M4-REQ-04b, M4-REQ-02c
    """
    result = assess(facts(data_categories=["public"], system_access="admin", hosting="on_premises"))
    assert result.score < TIER_THRESHOLDS[Tier.HIGH]
    assert result.tier is Tier.HIGH
    assert result.floors == ("admin_access",)


def test_health_data_with_write_access_is_critical():
    """Health, write, on premises scores 75 (HIGH); the floor makes it CRITICAL.

    Covers: M4-REQ-04b, M4-REQ-02c
    """
    result = assess(facts(data_categories=["health"], system_access="write", hosting="on_premises"))
    assert result.score < TIER_THRESHOLDS[Tier.CRITICAL]
    assert result.tier is Tier.CRITICAL
    assert result.floors == ("health_data_with_write_access",)


def test_health_data_with_admin_access_is_critical():
    """With current weights the score alone reaches CRITICAL here; the floor
    keeps it so if a weight is ever lowered.

    Covers: M4-REQ-04b
    """
    result = assess(facts(data_categories=["health"], system_access="admin", hosting="on_premises"))
    assert result.tier is Tier.CRITICAL


def test_floor_is_not_named_when_the_score_already_got_there():
    """Covers: M4-REQ-02c"""
    result = assess(VendorFacts(data_categories=["health"], system_access="admin"))
    assert result.tier is Tier.CRITICAL
    assert result.score >= TIER_THRESHOLDS[Tier.CRITICAL]
    assert result.floors == ()


def test_a_vague_request_is_critical():
    """ADR-0007's consequence, made concrete: silence is not safety.

    Covers: M4-REQ-03, ADR-0007
    """
    assert assess(VendorFacts()).tier is Tier.CRITICAL
