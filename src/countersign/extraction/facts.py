"""The facts an extractor returns, in one validated shape (M3-REQ-01).

Extracted facts cross a trust boundary: they may come from a language model
reading untrusted email. So they are a pydantic model that rejects unknown
fields and invalid values, and unknowns are explicit values rather than
blanks a later stage might read as "fine" (ADR-0007).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

UNKNOWN = "UNKNOWN"


class DataCategory(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    PERSONAL = "personal"
    HEALTH = "health"
    UNKNOWN = "unknown"


class SystemAccess(StrEnum):
    NONE = "none"
    READ = "read"
    WRITE = "write"
    ADMIN = "admin"
    UNKNOWN = "unknown"


class Hosting(StrEnum):
    VENDOR_CLOUD = "vendor_cloud"
    ON_PREMISES = "on_premises"
    UNKNOWN = "unknown"


class VendorFacts(BaseModel):
    """What an extractor found. ``missing`` is computed from the fields.

    If an extractor could set ``missing`` itself, a model could declare a
    request complete. Deriving it from the fields makes "what we do not
    know" a property of the data, which M4 scores as risk.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    vendor_name: str = UNKNOWN
    vendor_website: str | None = None
    service_summary: str | None = None
    data_categories: tuple[DataCategory, ...] = (DataCategory.UNKNOWN,)
    system_access: SystemAccess = SystemAccess.UNKNOWN
    hosting: Hosting = Hosting.UNKNOWN
    missing: tuple[str, ...] = Field(default=(), validate_default=True)

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        if data.get("missing") is None:
            data["missing"] = ()
        for key in ("vendor_name", "vendor_website", "service_summary"):
            value = data.get(key)
            if isinstance(value, str):
                value = " ".join(value.split())
                data[key] = value or None
        if not data.get("vendor_name") or data["vendor_name"].upper() == UNKNOWN:
            data["vendor_name"] = UNKNOWN
        categories = sorted(set(data.get("data_categories") or ()))
        if len(categories) > 1 and DataCategory.UNKNOWN in categories:
            categories.remove(DataCategory.UNKNOWN)
        data["data_categories"] = tuple(categories) or (DataCategory.UNKNOWN,)
        return data

    @model_validator(mode="after")
    def _compute_missing(self) -> VendorFacts:
        unknown = {
            "vendor_name": self.vendor_name == UNKNOWN,
            "vendor_website": self.vendor_website is None,
            "service_summary": self.service_summary is None,
            "data_categories": self.data_categories == (DataCategory.UNKNOWN,),
            "system_access": self.system_access is SystemAccess.UNKNOWN,
            "hosting": self.hosting is Hosting.UNKNOWN,
        }
        computed = tuple(sorted(k for k, v in unknown.items() if v))
        # A stored result read back carries its own list, which must agree.
        # Anything else is an extractor claiming to know more than it does.
        if self.missing and tuple(self.missing) != computed:
            raise ValueError("missing is computed from the other fields and does not match")
        object.__setattr__(self, "missing", computed)
        return self


class Extraction(BaseModel):
    """Facts plus where they came from, so a reviewer can weigh them."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    facts: VendorFacts
    extractor: Literal["heuristic", "llm"]
    model: str | None = None
    fallback_reason: str | None = None
    rejected_vendor_name: str | None = None
