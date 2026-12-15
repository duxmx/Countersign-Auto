"""Measuring an extractor against a labelled set (M12).

Two questions, because they have different costs. Which facts did the
extractor get wrong? And did those mistakes change the risk tier? A wrong
website changes nothing the reviewer acts on; health data read as unknown
drops a request from HIGH to MEDIUM. The tier comparison scores the
labelled facts and the extracted ones with the same policy, so a
difference is the extraction's doing, not the policy's.

Every email goes through ``extract_email``, so vendor grounding (ADR-0008)
applies exactly as it does in production.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from countersign.extraction.email import EmailText
from countersign.extraction.facts import VendorFacts
from countersign.extraction.pipeline import Extractor, extract_email
from countersign.risk import Tier, assess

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
    misses: tuple[Miss, ...]
    # Extracted tier below the labelled one: the request would get less
    # scrutiny than it needs (ADR-0007). The costly direction.
    under_rated: tuple[TierChange, ...]
    over_rated: tuple[TierChange, ...]

    def correct(self, field: str) -> int:
        return self.total - sum(1 for m in self.misses if m.field == field)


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
    over: list[TierChange] = []
    total = 0
    for sample in samples:
        total += 1
        e = sample["email"]
        email = EmailText(sender=e["sender"], subject=e["subject"], body=e["body"])
        facts = extract_email(extractor, email).facts
        got = facts.model_dump(mode="json")
        expected = sample["expected"]
        for field in FIELDS:
            if comparable(field, got[field]) != comparable(field, expected[field]):
                misses.append(Miss(sample["id"], field, expected[field], got[field]))
        labelled = assess(VendorFacts.model_validate(dict(expected))).tier
        extracted = assess(_labelled_only(facts)).tier
        if extracted.rank < labelled.rank:
            under.append(TierChange(sample["id"], labelled, extracted))
        elif extracted.rank > labelled.rank:
            over.append(TierChange(sample["id"], labelled, extracted))
    return EvaluationReport(total, tuple(misses), tuple(under), tuple(over))
