"""ADR-0008: the extractor never invents a vendor name, checked in code.

A prompt can ask a model not to guess; only code can make sure. Any vendor
name that does not appear in the email is replaced with UNKNOWN, and the
rejected name is handed back so the record shows what was refused.

The match is exact after case-folding and collapsing whitespace, and must
start and end on word boundaries, so "Acme Lab" is not found inside "Acme
Labs". Fuzzy matching would let a plausible near-miss through, which is the
failure this rule exists to stop.
"""

from __future__ import annotations

import re

from countersign.extraction.facts import UNKNOWN, VendorFacts


def _normalize(text: str) -> str:
    return " ".join(text.casefold().split())


def enforce_vendor_grounding(facts: VendorFacts, email_text: str) -> tuple[VendorFacts, str | None]:
    """Return facts whose vendor name appears in ``email_text``, and the
    name that was rejected, if any."""
    name = facts.vendor_name
    pattern = r"(?<!\w)" + re.escape(_normalize(name)) + r"(?!\w)"
    if name == UNKNOWN or re.search(pattern, _normalize(email_text)):
        return facts, None
    grounded = facts.model_copy(update={"vendor_name": UNKNOWN})
    # model_copy skips validation; rebuild so `missing` is recomputed.
    return VendorFacts.model_validate(grounded.model_dump(exclude={"missing"})), name
