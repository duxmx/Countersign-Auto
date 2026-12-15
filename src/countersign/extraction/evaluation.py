"""Measuring an extractor against a labelled set (M12).

Two questions, because they have different costs. Which facts did the
extractor get wrong? And did those mistakes change the risk tier? A wrong
website changes nothing the reviewer acts on; health data read as unknown
drops a request from HIGH to MEDIUM. The tier comparison scores the
labelled facts and the extracted ones with the same policy, so a
difference is the extraction's doing, not the policy's.

The tier can hide a dangerous miss. Missing the vendor's name adds points,
so health data read as unknown may still come out CRITICAL. A third
measure counts each data, access or hosting answer the policy scores below
its label (``under_scored``): the miss that would lower a tier wherever
nothing else made up for it.

Every email goes through ``extract_email``, so vendor grounding (ADR-0008)
applies exactly as it does in production.

A label may leave a field out, as some of the demo's do: that field is not
counted for that email, and the email's tier is not compared, since an
unlabelled field would be scored as unknown.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from countersign.extraction.email import EmailText
from countersign.extraction.facts import DataCategory, Hosting, SystemAccess, VendorFacts
from countersign.extraction.pipeline import Extractor, extract_email
from countersign.risk import Tier, assess
from countersign.risk.policy import ACCESS_POINTS, DATA_POINTS, HOSTING_POINTS

FIELDS = ("vendor_name", "vendor_website", "data_categories", "system_access", "hosting")


@dataclass(frozen=True)
class Miss:
    sample_id: str
    field: str
    expected: Any
    got: Any


@dataclass(frozen=True)
class TierChange:
    sample_id: str
    labelled: Tier
    extracted: Tier


@dataclass(frozen=True)
class EvaluationReport:
    total: int
    # field -> emails whose label states it
    labelled: Mapping[str, int]
    misses: tuple[Miss, ...]
    # Extracted tier below the labelled one: the request would get less
    # scrutiny than it needs (ADR-0007). The costly direction.
    under_rated: tuple[TierChange, ...]
    over_rated: tuple[TierChange, ...]
    # emails labelled in full, whose tiers were compared
    tiers_compared: int
    # Misses the policy scores below their label, whatever the tier did.
    under_scored: tuple[Miss, ...] = ()

    def correct(self, field: str) -> int:
        return self.labelled[field] - sum(1 for m in self.misses if m.field == field)


# What the policy scores an answer in each field it scores, as a JSON value.
_POINTS: Mapping[str, Callable[[Any], int]] = {
    "data_categories": lambda v: max(DATA_POINTS[DataCategory(c)] for c in v),
    "system_access": lambda v: ACCESS_POINTS[SystemAccess(v)],
    "hosting": lambda v: HOSTING_POINTS[Hosting(v)],
}


def load_set(path: Path) -> list[dict[str, Any]]:
    """The samples in a set file: each with an ``id``, an ``email`` and the
    ``expected`` facts. The demo's sample file has the same shape."""
    return json.loads(path.read_text(encoding="utf-8"))["emails"]


def comparable(field: str, value: Any) -> Any:
    """A value in the form two answers are compared in. Names and domains
    ignore case and spacing, as grounding does; categories are a set."""
    if field == "data_categories":
        return tuple(sorted(str(v) for v in value))
    if isinstance(value, str):
        return " ".join(value.casefold().split())
    return value


def _labelled_only(facts: VendorFacts) -> VendorFacts:
    """``facts`` without the fields the set does not label, so the tier
    comparison measures only what the labels cover."""
    return VendorFacts.model_validate(facts.model_dump(exclude={"missing", "service_summary"}))


def evaluate(extractor: Extractor, samples: Iterable[Mapping[str, Any]]) -> EvaluationReport:
    misses: list[Miss] = []
    under: list[TierChange] = []
    under_scored: list[Miss] = []
    over: list[TierChange] = []
    labelled = dict.fromkeys(FIELDS, 0)
    compared = 0
    total = 0
    for sample in samples:
        total += 1
        e = sample["email"]
        email = EmailText(sender=e["sender"], subject=e["subject"], body=e["body"])
        facts = extract_email(extractor, email).facts
        got = facts.model_dump(mode="json")
        expected = sample["expected"]
        for field in FIELDS:
            if field not in expected:
                continue
            labelled[field] += 1
            if comparable(field, got[field]) != comparable(field, expected[field]):
                miss = Miss(sample["id"], field, expected[field], got[field])
                misses.append(miss)
                points = _POINTS.get(field)
                if points and points(got[field]) < points(expected[field]):
                    under_scored.append(miss)
        if not set(FIELDS) <= set(expected):
            continue
        compared += 1
        want = assess(VendorFacts.model_validate(dict(expected))).tier
        have = assess(_labelled_only(facts)).tier
        if have.rank < want.rank:
            under.append(TierChange(sample["id"], want, have))
        elif have.rank > want.rank:
            over.append(TierChange(sample["id"], want, have))
    return EvaluationReport(
        total,
        labelled,
        tuple(misses),
        tuple(under),
        tuple(over),
        compared,
        tuple(under_scored),
    )
