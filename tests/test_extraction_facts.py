import pytest
from pydantic import ValidationError

from countersign.extraction import (
    UNKNOWN,
    DataCategory,
    Extraction,
    Hosting,
    SystemAccess,
    VendorFacts,
)


def test_empty_facts_are_all_unknown():
    """Nothing found means everything is listed as missing.

    Covers: M3-REQ-01b, ADR-0007
    """
    facts = VendorFacts()
    assert facts.vendor_name == UNKNOWN
    assert facts.data_categories == (DataCategory.UNKNOWN,)
    assert facts.missing == (
        "data_categories",
        "hosting",
        "service_summary",
        "system_access",
        "vendor_name",
        "vendor_website",
    )


def test_missing_is_computed_from_the_fields():
    """Covers: M3-REQ-01b"""
    facts = VendorFacts(
        vendor_name="Acme Labs",
        data_categories=["health"],
        system_access="read",
        hosting="vendor_cloud",
    )
    assert facts.missing == ("service_summary", "vendor_website")


def test_an_extractor_cannot_claim_completeness():
    """A supplied list that disagrees with the fields is refused; an empty one
    is the same as none, and the computed list wins.

    Covers: M3-REQ-01b, ADR-0007
    """
    with pytest.raises(ValidationError, match="does not match"):
        VendorFacts(vendor_name="Acme Labs", missing=["hosting"])
    assert "hosting" in VendorFacts(vendor_name="Acme Labs", missing=[]).missing


def test_facts_survive_a_round_trip():
    """Stored facts read back unchanged, missing list included.

    Covers: M3-REQ-01a
    """
    facts = VendorFacts(vendor_name="Acme Labs", data_categories=["health"])
    assert VendorFacts.model_validate_json(facts.model_dump_json()) == facts


def test_extra_fields_are_rejected():
    """Covers: M3-REQ-01c"""
    with pytest.raises(ValidationError):
        VendorFacts(vendor_name="Acme Labs", risk_tier="LOW")


@pytest.mark.parametrize(
    ("field", "value"),
    [("data_categories", ["secret"]), ("system_access", "root"), ("hosting", "moon")],
)
def test_invalid_values_are_rejected(field, value):
    """Covers: M3-REQ-01c"""
    with pytest.raises(ValidationError):
        VendorFacts(**{field: value})


def test_blank_and_spaced_values_are_normalized():
    """Covers: M3-REQ-01b"""
    facts = VendorFacts(vendor_name="  ", service_summary="  two   words ")
    assert facts.vendor_name == UNKNOWN
    assert facts.service_summary == "two words"


def test_unknown_category_is_dropped_beside_a_known_one():
    """Covers: M3-REQ-01b"""
    facts = VendorFacts(data_categories=["unknown", "personal", "personal"])
    assert facts.data_categories == (DataCategory.PERSONAL,)


def test_facts_are_immutable():
    """Covers: M3-REQ-01c"""
    with pytest.raises(ValidationError):
        VendorFacts().vendor_name = "Acme"


def test_extraction_records_its_provenance():
    """Covers: M3-REQ-01a"""
    record = Extraction(facts=VendorFacts(), extractor="heuristic")
    assert record.model is None
    with pytest.raises(ValidationError):
        Extraction(facts=VendorFacts(), extractor="guess")


def test_enums_have_unknown_members():
    """Covers: M3-REQ-01b"""
    assert SystemAccess.UNKNOWN and Hosting.UNKNOWN and DataCategory.UNKNOWN
