# Product

## Platform

web

## Stack

Python 3.11, Starlette serving server-rendered Jinja templates with
hand-written CSS; no JavaScript build step. Chosen over Streamlit because
approving is a governed write (exact payload, version-checked, audited) that
needs explicit HTTP, forms and sessions, and because the REST API (M9) can
share the same app. Streamlit was evaluated, not used (recorded as an ADR).

## Users

Taken from the job posting the project is built against (`docs/traceability.md`):

- **Reviewers** (primary): members of a vendor or cyber risk team who
  "approve every proposed action through a central dashboard" (JD-S3). They
  work the approval queue during the day on a desktop: read a request, its
  risk rationale and the exact email or ticket that would go out, then
  approve or reject it.
- **Auditors** (secondary): read the audit trail to see who decided what,
  and when, without being able to change anything.
- **Everyone with access**: monitors requests as they move from received to
  closed (JD-R3: "request monitoring, approval queues and audit trails").
- Administrators manage principals and keys; not a dashboard focus.

## Product Purpose

Countersign automates the paperwork of vendor onboarding and cyber risk
assessment while a person countersigns every action before it reaches
another system. The dashboard is where that countersignature happens.
Success: a reviewer can decide a proposal confidently in under a minute,
and anyone can later reconstruct why every action happened.

## Positioning

Nothing reaches another system until a named person approves it, and the
database enforces that, not a convention. Risk tiers come from written,
deterministic policy that explains each point; no model decides a tier.
What was approved is byte-for-byte what is sent, at most once. The audit
log cannot be edited or deleted, even with raw SQL.

## Operating Context

- Requests arrive by email (Microsoft Graph, or an in-memory mock) and are
  stored once each. Tickets go to ServiceNow (or a mock).
- A scheduled agent and an MCP assistant propose actions; neither can
  approve. Reviewers approve through operations guarded by a permission
  table.
- Every person and process authenticates with its own API key.
- Action lifecycle: pending, approved or rejected, executing, then
  executed, failed or unknown. An unknown outcome needs a person to settle
  it.
- Risk tiers: low, medium, high, critical, with floors (for example, health
  data with write access is always critical).

## Capabilities and Constraints

- Runs and is tested with zero credentials; no paid API calls.
- Optimistic locking on every write: a stale approval is refused, never
  applied over someone else's.
- Untrusted text (email subject and body, facts extracted from them) must
  be visibly distinguished from system text.
- Honesty rule: the UI and docs never claim what the code does not do;
  mocks are labelled as mocks.
- Prose in the repository avoids em dashes.
- Terminology: request, proposal or action, approve, reject, countersign,
  tier, floor, signal, unknown outcome, principal.

## Brand Commitments

- Name: Countersign. Line: "Governed automation for vendor risk
  onboarding."
- Binding reference from the user: take inspiration from the style of large
  biotech and pharma in-house tools. Inspiration only: no real company's
  name, logo, colours-as-brand or other brand assets may be used or
  imitated.

## Evidence on Hand

- Twelve synthetic sample vendor-request emails with hand-checked labels
  (`src/countersign/demo/sample_emails.json`). They are the demo data; they must be
  labelled as synthetic.
- No real users, vendors, testimonials, metrics or deployments exist. None
  may be invented.

## Product Principles

1. The person decides. The interface never makes approving easier than
   reading what is being approved.
2. Show exactly what will happen: the payload as it will be sent, the
   recipient, the version.
3. Every tier explains itself, point by point.
4. Unknown is risky, not safe: missing facts and unknown outcomes are
   surfaced, never hidden.
5. Everything is traceable to a named principal and a time.

## Accessibility & Inclusion

WCAG 2.2 AA (inferred: an internal enterprise tool, not confirmed by the
user). Full keyboard operation of the approval flow; status never conveyed
by colour alone.
