"""The policy's signals and floors in plain words, for people.

One wording, used by the dashboard and by the email and ticket a reviewer
approves, so the screen and what is sent never describe a signal
differently. ``Signal.reason`` stays as the policy's own terse rationale
in the stored assessment and the audit trail.
"""

from __future__ import annotations

from countersign.risk.policy import FLOORS, Assessment, Signal

FIELD_LABELS = {
    "vendor_name": "vendor",
    "vendor_website": "website",
    "service_summary": "service",
    "data_categories": "data",
    "system_access": "access",
    "hosting": "hosting",
}
ACCESS_PHRASES = {
    "none": "No access to our systems",
    "read": "Read access to our systems",
    "write": "Write access to our systems",
    "admin": "Admin access to our systems",
}
HOSTING_PHRASES = {
    "vendor_cloud": "Runs in the vendor's cloud",
    "on_premises": "Runs on our premises",
}


def signal_label(signal: Signal) -> str:
    """One signal in plain words. Unknowns say what they were scored as,
    because unknown is risky, not safe (ADR-0007)."""
    value = signal.value
    if signal.name == "data":
        if value == "unknown":
            return "Data not stated, scored as confidential"
        return f"{value.capitalize()} data"
    if signal.name == "system_access":
        if value == "unknown":
            return "Access not stated, scored as write"
        return ACCESS_PHRASES.get(value, signal.reason)
    if signal.name == "hosting":
        if value == "unknown":
            return "Hosting not stated, scored as the vendor's cloud"
        return HOSTING_PHRASES.get(value, signal.reason)
    if signal.name == "vendor_identified":
        return "Vendor not named, so it cannot be checked"
    if signal.name == "incomplete_intake":
        fields = [FIELD_LABELS.get(f.strip(), f.strip()) for f in value.split(",")]
        noun = "field" if len(fields) == 1 else "fields"
        return f"{len(fields)} {noun} not stated: {', '.join(fields)}"
    return signal.reason


def floors_of(assessment: Assessment) -> tuple[str, ...]:
    """Each floor that raised the tier, as its rule reads."""
    rules = {rule.name: rule.description for rule in FLOORS}
    return tuple(rules.get(name, name) for name in assessment.floors)


def floor_text(name: str) -> str:
    """One floor rule as it reads, or its name if the policy no longer has it."""
    return {rule.name: rule.description for rule in FLOORS}.get(name, name)
