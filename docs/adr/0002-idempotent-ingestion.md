# ADR-0002: Idempotent ingestion via unique source message ID

- **Status:** Accepted
- **Date:** 2026-12-09
- **Traces to:** JD-R4, JD-S2

## Context

Mailbox polling is at-least-once: a crash between reading a message and
recording it means it is read again. Without protection, every replay creates
a duplicate request and a duplicate ticket proposal.

## Decision

Each vendor request stores the mail system's message ID in a UNIQUE column.
Inserting an already-seen message is a no-op, so polling is effectively
exactly-once.

## Consequences

The connector must supply a stable message ID. One that cannot would need a
derived key, such as a hash of sender, timestamp and body.

## Enforced by

- Planned in M1: the UNIQUE constraint, and `test_duplicate_source_message_is_ignored`.
- Planned in M6: `test_ingest_twice_creates_no_duplicates`, with a deliberate
  resend in the sample data.

## Known gaps

None yet.
