"""What the dashboard says about records, without a browser (M8-REQ-02,
M8-REQ-03, M8-REQ-06c)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from countersign.extraction.facts import VendorFacts
from countersign.risk import wording
from countersign.risk.policy import assess
from countersign.web import views

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("ago", "text"),
    [
        (timedelta(seconds=20), "under a minute"),
        (timedelta(minutes=7), "7 min"),
        (timedelta(hours=2), "2 h"),
        (timedelta(hours=3, minutes=5), "3 h 5 min"),
        (timedelta(hours=47, minutes=59), "47 h 59 min"),
        (timedelta(days=3, hours=4), "3 days"),
        (timedelta(minutes=-5), "under a minute"),  # a clock behind the database
    ],
)
def test_waiting_time_reads_at_the_right_grain(ago, text):
    """Covers: M8-REQ-02a"""
    assert views.waited((NOW - ago).isoformat(), NOW) == text


def test_times_are_shown_in_utc_and_say_so():
    """Covers: M8-REQ-03a"""
    assert views.when("2026-12-11T09:15:42.123456+00:00") == "11 Dec 2026, 09:15 UTC"
    assert views.when("2026-12-11T10:15:00+01:00") == "11 Dec 2026, 09:15 UTC"
    assert views.when(None) == ""


@pytest.mark.parametrize(
    ("sender", "synthetic"),
    [
        ("clinops@pharma.example", True),
        ("clinops@PHARMA.EXAMPLE", True),
        ("clinops@pharma.example.", True),
        ("someone@example", True),
        ("clinops@contoso.com", False),
        ("clinops@example.com.evil.test", False),
        ("clinops@notexample", False),
        ("no-at-sign", False),
    ],
)
def test_only_the_reserved_example_domain_is_synthetic(sender, synthetic):
    """Covers: M8-REQ-06c"""
    assert views.is_synthetic(sender) is synthetic


def test_facts_mark_what_was_not_stated():
    """Covers: M8-REQ-03a, ADR-0007"""
    facts = views.facts_of(VendorFacts(vendor_name="Acme", system_access="read"))
    by_label = {f.label: f for f in facts}
    assert by_label["Vendor"].value == "Acme" and not by_label["Vendor"].missing
    assert by_label["Access"].value == "Read"
    for label in ("Data", "Hosting", "Website"):
        assert by_label[label].missing and by_label[label].value == "Not stated"


def test_signals_are_largest_first_on_one_fixed_scale():
    """Covers: M8-REQ-03a"""
    facts = VendorFacts(
        vendor_name="Acme", data_categories=("health",), system_access="read", hosting="on_premises"
    )
    rows = views.signals_of(assess(facts))
    assert [r.points for r in rows] == sorted((r.points for r in rows), reverse=True)
    assert rows[0].label == "Health data" and rows[0].ramp == 100
    read = next(r for r in rows if r.label == "Read access to our systems")
    assert read.ramp == round(100 * 10 / views.RAMP_MAX)


def test_every_signal_the_policy_can_raise_has_plain_words():
    """Covers: M8-REQ-03a"""
    assessment = assess(VendorFacts())  # everything unknown raises every signal
    names = {s.name for s in assessment.signals}
    assert names == {"data", "system_access", "hosting", "vendor_identified", "incomplete_intake"}
    for signal in assessment.signals:
        assert wording.signal_label(signal) != signal.reason


def test_floors_read_as_their_rules():
    """Covers: M8-REQ-03a"""
    facts = VendorFacts(
        vendor_name="Acme",
        vendor_website="acme.example",
        service_summary="kiosk",
        data_categories=("public",),
        system_access="admin",
        hosting="on_premises",
    )
    assessment = assess(facts)  # 40 points: MEDIUM, raised to HIGH by the floor
    assert wording.floors_of(assessment) == ("Admin access to company systems is at least HIGH.",)
