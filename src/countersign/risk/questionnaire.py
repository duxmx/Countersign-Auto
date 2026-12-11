"""Questionnaires that grow with the tier (M4-REQ-05).

The previous prototype sent every question to every vendor, LOW included:
the vendor wasted time and the questions that mattered were buried. Here a
question is included for one of three reasons, each recorded on it:

* its tier: core questions for LOW, more at each tier above;
* a fact that triggers it: health data, personal data, privileged access,
  the hosting model;
* a missing field: one clarifying question each, addressed to the
  requester rather than the vendor, since the requester left it out.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict

from countersign.extraction.facts import DataCategory, Hosting, SystemAccess, VendorFacts
from countersign.risk.policy import Tier

SECTIONS = ("core", "assurance", "data", "access", "hosting", "clarification")

Audience = Literal["vendor", "requester"]


@dataclass(frozen=True)
class Question:
    id: str
    section: str
    text: str
    min_tier: Tier | None = None
    trigger: Callable[[VendorFacts], bool] | None = None
    trigger_reason: str = ""


BANK: tuple[Question, ...] = (
    # Core: every vendor, every tier.
    Question("C01", "core", "What is your company's legal name and registered address?", Tier.LOW),
    Question("C02", "core", "Who is your security contact, and how can we reach them?", Tier.LOW),
    Question(
        "C03",
        "core",
        "Will you notify us of a security incident affecting our data, and within how many hours?",
        Tier.LOW,
    ),
    # Assurance: grows with the tier.
    Question(
        "A01",
        "assurance",
        "Do you hold a current SOC 2 Type II report or ISO 27001 certificate? Please attach it.",
        Tier.MEDIUM,
    ),
    Question("A02", "assurance", "How is our data encrypted in transit and at rest?", Tier.MEDIUM),
    Question("A03", "assurance", "Which subprocessors would handle our data?", Tier.MEDIUM),
    Question(
        "A04",
        "assurance",
        "Please share the summary of your most recent independent penetration test.",
        Tier.HIGH,
    ),
    Question(
        "A05",
        "assurance",
        "How do you enforce multi-factor authentication and least-privilege access for your staff?",
        Tier.HIGH,
    ),
    Question(
        "A06",
        "assurance",
        "How long do you keep our data, and how is it deleted at the end of the contract?",
        Tier.HIGH,
    ),
    Question(
        "A07",
        "assurance",
        "Describe your business continuity and disaster recovery arrangements, "
        "including recovery time objectives.",
        Tier.HIGH,
    ),
    Question("A08", "assurance", "Will you accept a right-to-audit clause?", Tier.CRITICAL),
    Question(
        "A09",
        "assurance",
        "Do staff with access to our data undergo background checks?",
        Tier.CRITICAL,
    ),
    Question(
        "A10",
        "assurance",
        "In which countries will our data be stored and processed?",
        Tier.CRITICAL,
    ),
    # Triggered by the facts, whatever the tier.
    Question(
        "D01",
        "data",
        "How do you meet HIPAA and GxP requirements, including 21 CFR Part 11 for electronic records?",
        trigger=lambda f: DataCategory.HEALTH in f.data_categories,
        trigger_reason="the vendor would handle health data",
    ),
    Question(
        "D02",
        "data",
        "Will you sign a data processing agreement, and how do you meet GDPR obligations "
        "for personal data?",
        trigger=lambda f: DataCategory.PERSONAL in f.data_categories,
        trigger_reason="the vendor would handle personal data",
    ),
    Question(
        "X01",
        "access",
        "How are your accounts on our systems managed, and is every change you make logged?",
        trigger=lambda f: f.system_access in (SystemAccess.WRITE, SystemAccess.ADMIN),
        trigger_reason="the vendor would change data on company systems",
    ),
    Question(
        "X02",
        "access",
        "Who at your company would hold administrator access, and how often is it reviewed?",
        trigger=lambda f: f.system_access is SystemAccess.ADMIN,
        trigger_reason="the vendor would hold admin access",
    ),
    Question(
        "H01",
        "hosting",
        "Which cloud provider and regions host the service?",
        trigger=lambda f: f.hosting is Hosting.VENDOR_CLOUD,
        trigger_reason="the service runs on the vendor's infrastructure",
    ),
    Question(
        "H02",
        "hosting",
        "How do you deliver security patches for software installed on our systems?",
        trigger=lambda f: f.hosting is Hosting.ON_PREMISES,
        trigger_reason="the vendor's software would run on company systems",
    ),
)

# One question to the requester for each field the request left out.
CLARIFICATIONS: dict[str, str] = {
    "vendor_name": "Which company do you want to engage?",
    "vendor_website": "What is the vendor's website?",
    "service_summary": "What will the vendor do for you?",
    "data_categories": "What data will the vendor receive or process?",
    "system_access": "What access to our systems will the vendor need, if any?",
    "hosting": "Will the service run on the vendor's infrastructure or on ours?",
}


class QuestionItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    section: str
    audience: Audience
    text: str
    reason: str


class Questionnaire(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tier: Tier
    questions: tuple[QuestionItem, ...]

    def for_audience(self, audience: Audience) -> tuple[QuestionItem, ...]:
        return tuple(q for q in self.questions if q.audience == audience)


def build_questionnaire(facts: VendorFacts, tier: Tier) -> Questionnaire:
    """The questions for ``facts`` at ``tier``: by tier, by trigger, by gap."""
    chosen: dict[str, QuestionItem] = {}
    for q in BANK:
        if q.min_tier is not None and q.min_tier.rank <= tier.rank:
            reason = f"asked of every {q.min_tier.value} vendor and above"
        elif q.trigger is not None and q.trigger(facts):
            reason = q.trigger_reason
        else:
            continue
        chosen.setdefault(
            q.id,
            QuestionItem(id=q.id, section=q.section, audience="vendor", text=q.text, reason=reason),
        )
    for n, field in enumerate(facts.missing, start=1):
        qid = f"Q{n:02d}"
        chosen[qid] = QuestionItem(
            id=qid,
            section="clarification",
            audience="requester",
            text=CLARIFICATIONS[field],
            reason=f"the request did not state {field.replace('_', ' ')}",
        )
    ordered = sorted(chosen.values(), key=lambda q: (SECTIONS.index(q.section), q.id))
    return Questionnaire(tier=tier, questions=tuple(ordered))
