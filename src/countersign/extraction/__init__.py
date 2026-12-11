"""Turn a vendor request email into validated facts (M3).

Two extractors share one schema: deterministic rules, and Claude with
structured outputs when an API key is configured. Every result passes the
vendor-name grounding check (ADR-0008) on its way out.
"""

from __future__ import annotations

from countersign.extraction.facts import (
    UNKNOWN,
    DataCategory,
    Extraction,
    Hosting,
    SystemAccess,
    VendorFacts,
)

__all__ = [
    "UNKNOWN",
    "DataCategory",
    "Extraction",
    "Hosting",
    "SystemAccess",
    "VendorFacts",
]
