"""The policy document and the code must say the same thing (M4-REQ-06b)."""

from pathlib import Path

from countersign.extraction import DataCategory
from countersign.risk.policy import (
    ACCESS_POINTS,
    DATA_POINTS,
    FLOORS,
    HOSTING_POINTS,
    MISSING_FIELD_POINTS,
    POLICY_VERSION,
    TIER_THRESHOLDS,
    UNIDENTIFIED_VENDOR_POINTS,
)

DOC = (Path(__file__).resolve().parents[1] / "docs" / "risk-policy.md").read_text(encoding="utf-8")
HEADERS = {"Value", "Tier", "Rule", "Signal"}


def table(doc, heading):
    """Rows of the first table under ``heading``, as {first cell: second cell}."""
    rows = {}
    for line in doc.split(heading, 1)[1].splitlines()[1:]:
        if line.startswith("#"):
            break
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 2 and cells[0] not in HEADERS and set(cells[1]) - {"-"}:
            rows[cells[0]] = cells[1]
    assert rows, f"no table found under {heading}"
    return rows


def points(doc, heading):
    return {k: int(v) for k, v in table(doc, heading).items()}


def by_value(mapping):
    return {k.value: v for k, v in mapping.items()}


def test_policy_document_matches_the_code():
    """Covers: M4-REQ-06b"""
    assert f"Policy version: `{POLICY_VERSION}`" in DOC
    assert points(DOC, "### Data") == by_value(DATA_POINTS)
    assert points(DOC, "### System access") == by_value(ACCESS_POINTS)
    assert points(DOC, "### Hosting") == by_value(HOSTING_POINTS)
    assert points(DOC, "### Other signals") == {
        "vendor not identified": UNIDENTIFIED_VENDOR_POINTS,
        "each missing field": MISSING_FIELD_POINTS,
    }
    assert points(DOC, "## Tiers") == by_value(TIER_THRESHOLDS)
    assert table(DOC, "## Floors") == {rule.name: rule.tier.value for rule in FLOORS}


def test_a_changed_number_in_the_document_is_noticed():
    """Control: the comparison above can fail.

    Covers: M4-REQ-06b
    """
    edited = DOC.replace("| health | 50 |", "| health | 45 |")
    assert edited != DOC
    assert points(edited, "### Data")["health"] != DATA_POINTS[DataCategory.HEALTH]
