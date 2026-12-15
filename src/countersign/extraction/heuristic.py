"""Deterministic extraction: the floor that always works (M3-REQ-02).

Keyword rules, matched sentence by sentence. It needs no network and no
credentials, gives the same answer every time, and is what runs whenever no
model is configured or the model fails. It is deliberately narrow: it finds
what is stated plainly and leaves the rest UNKNOWN, which M4 scores as risk.

Negation is scoped to its own sentence. "We will not share patient data"
excludes health data; it must not cancel "personal data" in the next
sentence. The previous prototype let negation leak across sentences.

A keyword matches its plural too ("patient" finds "patients"). The words
for health and personal data and for write and admin access go wider than
"stated plainly", because missing one of those scores a request below its
label, the mistake ADR-0007 does not absorb: unknown data scores below
personal and health data, unknown access below admin, and health data with
write access is CRITICAL. A word found on weak evidence there only raises
a score. The lists were widened against the first two held-out batches and
measured on a third (``docs/evaluation.md``). A word that finds a low-risk
category on weak evidence lowers one, so "internal" does not count when it
describes the network or systems.
"""

from __future__ import annotations

import re

from countersign.extraction.email import EmailText
from countersign.extraction.facts import (
    DataCategory,
    Extraction,
    Hosting,
    SystemAccess,
    VendorFacts,
)

_SENTENCE_BREAK = re.compile(r"(?<=[.!?;])\s+|\n+")
_NEGATIONS = re.compile(
    r"\b(?:not|no|never|without|won't|don't|doesn't|isn't|aren't|cannot|can't)\b"
)

_NAME = r"([A-Z][A-Za-z0-9&'-]*(?:\s+[A-Z][A-Za-z0-9&'-]*){0,3})"
_VENDOR_PATTERNS = (
    re.compile(r"(?i:vendor(?:\s+request)?):\s*" + _NAME),
    re.compile(r"\b(?i:onboard|engage|evaluate|bring\s+on|work\s+with|contract\s+with)\s+" + _NAME),
)
_DOMAIN = re.compile(
    r"(?<![@\w.-])(?:https?://)?(?:www\.)?((?:[a-z0-9-]+\.)+(?:com|org|net|io|ai|bio|example))\b"
)

_CATEGORIES: dict[DataCategory, tuple[str, ...]] = {
    DataCategory.HEALTH: (
        "patient",
        "phi",
        "medical record",
        "health record",
        "health data",
        "health information",
        "clinical data",
        "medical history",
        "diagnosis",
        "diagnoses",
        "occupational health",
        "adverse event",
        "adverse reaction",
        "side effect",
        # The people a study collects data about, and what it takes from them.
        "study participant",
        "trial participant",
        "participants in",
        "study subject",
        "trial subject",
        "subjects in",
        "enrolled in",
        "volunteer",
        "blood",
        "serum",
        "plasma",
        "tissue",
        "saliva",
        "biological sample",
        "scan",
        "genotype",
        "genetic",
    ),
    DataCategory.PERSONAL: (
        "personal data",
        "personal details",
        "pii",
        "names and emails",
        "employee data",
        "employee record",
        "roster",
        "names",
        "home address",
        "address",
        "email address",
        "phone number",
        "contact details",
        "date of birth",
        "dates of birth",
        "bank account",
        "salary",
        "salaries",
    ),
    DataCategory.CONFIDENTIAL: ("confidential", "proprietary", "trade secret"),
    DataCategory.INTERNAL: ("internal",),
    DataCategory.PUBLIC: ("publicly available", "public website", "public information"),
}

# Highest first: when several are stated, the broadest access wins.
_ACCESS: tuple[tuple[SystemAccess, tuple[str, ...]], ...] = (
    (
        SystemAccess.ADMIN,
        (
            "admin access",
            "administrator access",
            "admin rights",
            "admin account",
            "admin privilege",
            "administrator",
            "domain admin",
            "privileged",
            "superuser",
            "root access",
            "full access",
        ),
    ),
    (
        SystemAccess.WRITE,
        ("write access", "write back", "upload", "modify", "edit", "update", "create", "delete"),
    ),
    (SystemAccess.READ, ("read-only", "read only", "read access", "view access")),
)
# "Internal" describing infrastructure, not data: a penetration test of the
# internal network handles no internal documents.
_NOT_DATA = re.compile(r"\binternal\s+(?:network|system|server|environment)s?\b")

_NO_ACCESS = ("no access", "no system access", "does not need access", "doesn't need access")

_HOSTING: dict[Hosting, tuple[str, ...]] = {
    Hosting.VENDOR_CLOUD: ("saas", "cloud", "hosted", "their platform", "their portal"),
    Hosting.ON_PREMISES: ("on-premises", "on premises", "on-prem", "on our servers"),
}


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_BREAK.split(text) if s.strip()]


def _affirmed(sentences: list[str], keywords: tuple[str, ...]) -> bool:
    """Whether any keyword appears in a sentence without a negation before it."""
    for sentence in sentences:
        lowered = sentence.lower()
        for keyword in keywords:
            pattern = r"(?<!\w)" + re.escape(keyword) + r"(?:s|es)?(?!\w)"
            for match in re.finditer(pattern, lowered):
                if not _NEGATIONS.search(lowered[: match.start()]):
                    return True
    return False


def _mentioned(sentences: list[str], phrases: tuple[str, ...]) -> bool:
    return any(p in s.lower() for s in sentences for p in phrases)


def _vendor(email: EmailText) -> str | None:
    for source in (email.subject, email.body):
        for pattern in _VENDOR_PATTERNS:
            match = pattern.search(source)
            if match:
                return match.group(1).strip(" .,;:")
    return None


def _website(email: EmailText) -> str | None:
    own = email.sender_domain
    for match in _DOMAIN.finditer(email.text.lower()):
        domain = match.group(1)
        if own and (domain == own or domain.endswith("." + own)):
            continue
        return domain
    return None


def _summary(sentences: list[str], vendor: str | None) -> str | None:
    if vendor is None:
        return None
    for sentence in sentences:
        if vendor in sentence:
            return sentence[:300]
    return None


class HeuristicExtractor:
    """Rules only. Same input, same output."""

    name = "heuristic"

    def extract(self, email: EmailText) -> Extraction:
        sentences = _sentences(email.body)
        vendor = _vendor(email)

        about_data = [_NOT_DATA.sub(" ", s.lower()) for s in sentences]
        categories = [c for c, words in _CATEGORIES.items() if _affirmed(about_data, words)]

        access = SystemAccess.UNKNOWN
        for level, words in _ACCESS:
            if _affirmed(sentences, words):
                access = level
                break
        else:
            if _mentioned(sentences, _NO_ACCESS):
                access = SystemAccess.NONE

        found = [h for h, words in _HOSTING.items() if _affirmed(sentences, words)]
        # Both stated is a contradiction the rules cannot settle: unknown.
        hosting = found[0] if len(found) == 1 else Hosting.UNKNOWN

        facts = VendorFacts(
            vendor_name=vendor or "",
            vendor_website=_website(email),
            service_summary=_summary(_sentences(email.text), vendor),
            data_categories=categories,
            system_access=access,
            hosting=hosting,
        )
        return Extraction(facts=facts, extractor="heuristic")
