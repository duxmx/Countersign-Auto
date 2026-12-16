# Architecture Decision Records

An ADR records one design decision: the context that forced it, what was
decided, and what it costs.

## Rules

- **Append-only.** An accepted ADR is never rewritten. To change a decision,
  write a new ADR that says `Supersedes ADR-NNNN`, and change only the old
  one's `Status` line to `Superseded by ADR-MMMM`, or `Superseded in part
  by ADR-MMMM` with what it replaces when the rest still stands.
- **Numbers are permanent.** Never reused or renumbered.
- **Evidence is real.** `Enforced by` names code a reviewer can open and tests
  that fail if the decision is broken. Until the enforcing milestone lands it
  says `Planned`, with the milestone and the test that will prove it. Filling
  it in when the evidence exists is allowed; changing the decision is not.
- Typo and link fixes are allowed. Changes of meaning are not.

ADR-0001 to ADR-0008 are the design invariants. They were written in M0,
before any of the code that implements them. Each states the stronger form of
a rule that a previous prototype of this project only partly enforced; the
`Context` section says where.

## Index

| ADR | Title | Status | Enforced in |
|---|---|---|---|
| [0001](0001-agent-cannot-approve-its-own-proposals.md) | No principal can approve its own proposal | Accepted | M1 (database floor), M2, M6 (rule 3) |
| [0002](0002-idempotent-ingestion.md) | Idempotent ingestion via unique source message ID | Accepted | M1, M5, M6, M9 |
| [0003](0003-optimistic-locking-on-every-write.md) | Optimistic locking on every write to a mutable row | Accepted | M1 |
| [0004](0004-append-only-audit-log.md) | The audit log is append-only, enforced by the database | Accepted | M1 |
| [0005](0005-deterministic-risk-tiering.md) | Risk tiering is deterministic policy, not model output | Accepted | M4 |
| [0006](0006-zero-credentials.md) | The system runs and is tested with zero credentials | Accepted | M0 onward, M5 (connectors) |
| [0007](0007-unknown-is-risky.md) | Unknown is treated as risky, not safe | Accepted | M4 |
| [0008](0008-never-invent-a-vendor.md) | The extractor never invents a vendor name | Accepted | M3 |
| [0009](0009-plan-first-spec-driven-development.md) | Plan-first, spec-driven development with traceability IDs | Accepted | M0 onward |
| [0010](0010-api-keys-bound-to-principals.md) | API keys are hashed and bound to principals | Superseded in part by 0020 | M2 |
| [0011](0011-retry-only-where-a-repeat-is-safe.md) | Retry an external call only where a repeat is safe | Accepted | M5 |
| [0012](0012-what-is-approved-is-what-is-executed.md) | What is approved is exactly what is executed, at most once | Accepted | M6 |
| [0013](0013-no-tool-can-countersign.md) | No tool can countersign | Accepted | M7 |
| [0014](0014-starlette-over-streamlit.md) | Starlette over Streamlit for the approval dashboard | Accepted | M8 |
| [0015](0015-server-side-dashboard-sessions.md) | Dashboard sessions are server-side and bound to a key | Superseded in part by 0020 | M8 |
| [0016](0016-rest-api-reports-and-takes-in-never-countersigns.md) | The REST API takes requests in and reports, and never countersigns | Accepted | M9 |
| [0017](0017-no-principal-can-lock-itself-out.md) | No principal can take away its own access | Superseded in part by 0022 | M10 |
| [0018](0018-close-by-hand-only-with-nothing-in-flight.md) | A request closes by hand only with nothing in flight | Accepted | M11 |
| [0019](0019-a-finished-ticket-closes-only-with-nothing-in-flight.md) | A finished ticket closes its request only with nothing in flight | Accepted | fix after M11 |
| [0020](0020-people-sign-in-with-microsoft-keys-are-for-software.md) | People sign in with Microsoft; keys are for software | Accepted | M13 |
| [0021](0021-in-a-container-the-host-keeps-the-dashboard-local.md) | In a container, the host keeps the dashboard local | Accepted | after M13 |
| [0022](0022-every-key-expires-and-expiry-cannot-lock-everyone-out.md) | Every key expires, and expiry cannot lock everyone out | Accepted | M14 |
| [0023](0023-wrong-guesses-at-a-key-are-throttled-by-prefix.md) | Wrong guesses at a key are throttled by its prefix | Accepted | M15 |
