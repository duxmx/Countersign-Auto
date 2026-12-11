import pytest

from countersign.extraction import UNKNOWN, VendorFacts
from countersign.extraction.grounding import enforce_vendor_grounding

EMAIL = "Hi team,\nWe would like to onboard Acme   Labs for\nassay work."


def test_named_vendor_is_kept():
    """Covers: M3-REQ-04"""
    facts, rejected = enforce_vendor_grounding(VendorFacts(vendor_name="Acme Labs"), EMAIL)
    assert facts.vendor_name == "Acme Labs"
    assert rejected is None


def test_match_ignores_case_and_line_breaks():
    """Covers: M3-REQ-04"""
    text = "please onboard ACME\nLABS soon"
    facts, rejected = enforce_vendor_grounding(VendorFacts(vendor_name="Acme Labs"), text)
    assert facts.vendor_name == "Acme Labs" and rejected is None


def test_invented_vendor_is_replaced_with_unknown():
    """Covers: M3-REQ-04a, ADR-0008"""
    facts, rejected = enforce_vendor_grounding(VendorFacts(vendor_name="Globex Corp"), EMAIL)
    assert facts.vendor_name == UNKNOWN
    assert "vendor_name" in facts.missing
    assert rejected == "Globex Corp"


@pytest.mark.parametrize(
    "near_miss", ["Acme Lab Inc", "Acme Laboratories", "AcmeLabs", "Acme Lab", "Ac"]
)
def test_near_misses_are_not_accepted(near_miss):
    """A plausible variant is still an invention.

    Covers: M3-REQ-04a, ADR-0008
    """
    facts, rejected = enforce_vendor_grounding(VendorFacts(vendor_name=near_miss), EMAIL)
    assert facts.vendor_name == UNKNOWN
    assert rejected == near_miss


def test_unknown_passes_through():
    """Covers: M3-REQ-04b"""
    facts, rejected = enforce_vendor_grounding(VendorFacts(), EMAIL)
    assert facts.vendor_name == UNKNOWN and rejected is None


def test_other_facts_survive_a_rejection():
    """Covers: M3-REQ-04"""
    original = VendorFacts(vendor_name="Globex", data_categories=["health"], hosting="vendor_cloud")
    facts, _ = enforce_vendor_grounding(original, EMAIL)
    assert facts.data_categories == original.data_categories
    assert facts.hosting == original.hosting


def test_punctuation_next_to_the_name_is_fine():
    """Covers: M3-REQ-04"""
    text = "Vendor: Acme Labs, Inc. (acme.example)"
    facts, rejected = enforce_vendor_grounding(VendorFacts(vendor_name="Acme Labs"), text)
    assert facts.vendor_name == "Acme Labs" and rejected is None
