"""The risk policy: facts in, a tier and its reasons out (ADR-0005, ADR-0007).

No model takes part. A reviewer asking "why is this vendor HIGH?" gets the
list of signals and points that add up to the score, and the name of any
floor rule that raised the tier. The same facts always give the same answer.

The weights are policy judgements, not fitted to data; ``docs/risk-policy.md``
explains them, and a test keeps that document and this module in step.
Changing a weight means changing ``POLICY_VERSION``, which every stored
assessment records, so an old tier never silently changes meaning.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from pydantic import BaseModel, ConfigDict

from countersign.extraction.facts import UNKNOWN, DataCategory, Hosting, SystemAccess, VendorFacts

POLICY_VERSION = "2026-12-11.1"


class Tier(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"

    @property
    def rank(self) -> int:
        return list(Tier).index(self)


# Unknown data scores like confidential: assume sensitive until told otherwise
# (ADR-0007). Only the most sensitive category counts.
DATA_POINTS: Mapping[DataCategory, int] = MappingProxyType(
    {
        DataCategory.PUBLIC: 0,
        DataCategory.INTERNAL: 10,
        DataCategory.CONFIDENTIAL: 30,
        DataCategory.UNKNOWN: 30,
        DataCategory.PERSONAL: 35,
        DataCategory.HEALTH: 50,
    }
)
# Unknown access scores like write.
ACCESS_POINTS: Mapping[SystemAccess, int] = MappingProxyType(
    {
        SystemAccess.NONE: 0,
        SystemAccess.READ: 10,
        SystemAccess.UNKNOWN: 20,
        SystemAccess.WRITE: 20,
        SystemAccess.ADMIN: 35,
    }
)
# Unknown hosting scores like vendor cloud: assume the data leaves.
HOSTING_POINTS: Mapping[Hosting, int] = MappingProxyType(
    {
        Hosting.ON_PREMISES: 5,
        Hosting.VENDOR_CLOUD: 10,
        Hosting.UNKNOWN: 10,
    }
)
UNIDENTIFIED_VENDOR_POINTS = 10
MISSING_FIELD_POINTS = 3

# Lowest score for each tier above LOW.
TIER_THRESHOLDS: Mapping[Tier, int] = MappingProxyType(
    {Tier.MEDIUM: 25, Tier.HIGH: 50, Tier.CRITICAL: 80}
)


@dataclass(frozen=True)
class FloorRule:
    name: str
    tier: Tier
    description: str
    applies: Callable[[VendorFacts], bool]


FLOORS: tuple[FloorRule, ...] = (
    FloorRule(
        name="admin_access",
        tier=Tier.HIGH,
        description="Admin access to company systems is at least HIGH.",
        applies=lambda f: f.system_access is SystemAccess.ADMIN,
    ),
    FloorRule(
        name="health_data_with_write_access",
        tier=Tier.CRITICAL,
        description="Health data with write or admin access is CRITICAL.",
        applies=lambda f: (
            DataCategory.HEALTH in f.data_categories
            and f.system_access in (SystemAccess.WRITE, SystemAccess.ADMIN)
        ),
    ),
)


class Signal(BaseModel):
    """One line of the rationale."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    value: str
    points: int
    reason: str


class Assessment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    score: int
    tier: Tier
    signals: tuple[Signal, ...]
    floors: tuple[str, ...]
    policy_version: str


def tier_for_score(score: int) -> Tier:
    tier = Tier.LOW
    for candidate, threshold in TIER_THRESHOLDS.items():
        if score >= threshold:
            tier = candidate
    return tier


def _signals(facts: VendorFacts) -> list[Signal]:
    data = max(facts.data_categories, key=lambda c: DATA_POINTS[c])
    signals = [
        Signal(
            name="data",
            value=data.value,
            points=DATA_POINTS[data],
            reason=f"most sensitive data the vendor would handle: {data.value}",
        ),
        Signal(
            name="system_access",
            value=facts.system_access.value,
            points=ACCESS_POINTS[facts.system_access],
            reason=f"access to company systems: {facts.system_access.value}",
        ),
        Signal(
            name="hosting",
            value=facts.hosting.value,
            points=HOSTING_POINTS[facts.hosting],
            reason=f"where it runs: {facts.hosting.value}",
        ),
    ]
    if facts.vendor_name == UNKNOWN:
        signals.append(
            Signal(
                name="vendor_identified",
                value="no",
                points=UNIDENTIFIED_VENDOR_POINTS,
                reason="the request does not name the vendor, so it cannot be checked",
            )
        )
    if facts.missing:
        signals.append(
            Signal(
                name="incomplete_intake",
                value=", ".join(facts.missing),
                points=MISSING_FIELD_POINTS * len(facts.missing),
                reason=f"{len(facts.missing)} field(s) not stated in the request",
            )
        )
    return [s for s in signals if s.points > 0]


def assess(facts: VendorFacts) -> Assessment:
    """Score ``facts``, apply the floors, and explain every point."""
    signals = _signals(facts)
    score = sum(s.points for s in signals)
    tier = tier_for_score(score)
    raised = []
    for rule in FLOORS:
        if rule.applies(facts) and rule.tier.rank > tier.rank:
            tier = rule.tier
            raised.append(rule.name)
    return Assessment(
        score=score,
        tier=tier,
        signals=tuple(signals),
        floors=tuple(raised),
        policy_version=POLICY_VERSION,
    )
