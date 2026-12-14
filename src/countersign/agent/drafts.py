"""The email and the ticket a request turns into (M6-REQ-01).

Plain templates over the stored request, its facts and its assessment. No
model writes this text: the reviewer approves exactly what is sent, and the
reasons given are the policy's own signals, in the same plain words the
reviewer reads on the decision screen (ADR-0005).

The email goes to the requester, not the vendor. The request names a vendor
but not a contact at it, and inventing an address is the kind of guess
ADR-0008 forbids. The requester forwards the vendor's questions.
"""

from __future__ import annotations

from countersign.agent.payloads import CreateTicketPayload, SendEmailPayload
from countersign.connectors.models import TicketPriority
from countersign.db.models import VendorRequest
from countersign.extraction.facts import UNKNOWN, VendorFacts
from countersign.refs import request_ref
from countersign.risk.policy import Tier
from countersign.risk.store import AssessmentRecord
from countersign.risk.wording import floor_text, signal_label

PRIORITY: dict[Tier, TicketPriority] = {
    Tier.CRITICAL: TicketPriority.HIGH,
    Tier.HIGH: TicketPriority.HIGH,
    Tier.MEDIUM: TicketPriority.MEDIUM,
    Tier.LOW: TicketPriority.LOW,
}

FOOTER = (
    "This message was prepared by Countersign from the risk policy and was "
    "approved by a reviewer before it was sent."
)


def vendor_label(facts: VendorFacts) -> str:
    return facts.vendor_name if facts.vendor_name != UNKNOWN else "an unnamed vendor"


def draft_email(
    request: VendorRequest, facts: VendorFacts, record: AssessmentRecord
) -> SendEmailPayload:
    vendor = vendor_label(facts)
    assessment = record.assessment
    verdict = (
        f'Your request "{request.subject}" about {vendor} has been assessed as '
        f"{assessment.tier.value} risk (score {assessment.score}, "
        f"policy {assessment.policy_version})."
    )
    lines = [
        "Hello,",
        "",
        verdict,
        "",
        "Why:",
        *_reasons(record),
    ]
    vendor_questions = record.questionnaire.for_audience("vendor")
    if vendor_questions:
        lines += [
            "",
            f"Questions for {vendor}:",
            "Please forward these to your contact at the vendor and send us their answers.",
            *_numbered(q.text for q in vendor_questions),
        ]
    own_questions = record.questionnaire.for_audience("requester")
    if own_questions:
        lines += [
            "",
            "Questions for you:",
            "Your request did not say the following. Please reply with the answers.",
            *_numbered(q.text for q in own_questions),
        ]
    lines += ["", FOOTER]
    return SendEmailPayload(
        to=(request.sender,),
        subject=f"Vendor risk review: {vendor} ({assessment.tier.value})",
        body="\n".join(lines),
    )


def draft_ticket(
    request: VendorRequest, facts: VendorFacts, record: AssessmentRecord
) -> CreateTicketPayload:
    vendor = vendor_label(facts)
    assessment = record.assessment
    tier_line = (
        f"Tier: {assessment.tier.value}, score {assessment.score}, "
        f"policy {assessment.policy_version}"
    )
    vendor_count = len(record.questionnaire.for_audience("vendor"))
    requester_count = len(record.questionnaire.for_audience("requester"))
    # The ticket and the email are separate proposals, each decided on its
    # own, and a filed ticket is never rewritten. So it says only what is
    # true whatever the email's fate: it was proposed, and goes out only if
    # approved. "Emailed" was false whenever the email was rejected.
    questionnaire_line = (
        "Questionnaire: proposed separately as an email to the requester, with "
        f"{_count(vendor_count, 'question')} to forward to the vendor and "
        f"{_count(requester_count, 'question')} for the requester. It is sent only "
        "if a reviewer approves it."
    )
    lines = [
        f"Vendor: {vendor}",
        f"Requested by: {request.sender}",
        f'Request: "{request.subject}" ({request_ref(request.id)})',
        tier_line,
        "",
        "Rationale:",
        *_reasons(record),
        "",
        questionnaire_line,
    ]
    summary = f"Vendor risk review: {vendor} [{assessment.tier.value}]"
    if len(summary) > 160:
        summary = summary[:157] + "..."
    return CreateTicketPayload(
        summary=summary,
        description="\n".join(lines),
        priority=PRIORITY[assessment.tier],
        requester=request.sender,
    )


def _reasons(record: AssessmentRecord) -> list[str]:
    lines = [f"- {signal_label(s)} (+{s.points})" for s in record.assessment.signals]
    lines += [f"- Minimum tier applied: {floor_text(f)}" for f in record.assessment.floors]
    return lines


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _numbered(texts) -> list[str]:
    return [f"{n:>2}. {text}" for n, text in enumerate(texts, start=1)]
