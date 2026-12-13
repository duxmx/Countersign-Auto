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

- M1: `source_message_id` is UNIQUE in `vendor_requests`, and
  `ingest_request` (`src/countersign/db/requests.py`) turns a repeat into a
  no-op that returns the stored request and writes no audit entry. Tests:
  `test_duplicate_source_message_is_ignored`,
  `test_unique_constraint_holds_for_raw_sql`.
- M5: `poll_inbox` (`src/countersign/operations.py`) fetches from the newest
  stored time, inclusive, and keys each message on its internet message ID,
  so at-least-once delivery becomes one request per message
  (`test_polling_twice_ingests_each_message_once`,
  `test_a_message_delivered_twice_is_one_request`,
  `test_polling_graph_end_to_end`).
- M6, through the whole agent: the test inbox holds the twelve sample
  emails plus a deliberate resend of the first, and two agent runs over it
  store twelve requests (`test_ingest_twice_creates_no_duplicates` in
  `tests/test_agent_run.py`).
- M9, over HTTP: `POST /api/v1/requests` goes through the same insert, so
  a client retrying after a timeout gets 200 and the stored request with
  nothing written (`test_the_same_request_again_is_200_and_writes_nothing`),
  and an ID reused with other content is refused with 409, unchanged
  (`test_the_same_id_with_other_content_is_409_and_changes_nothing`).

## Known gaps

- The poll's starting point is the newest stored `received_at`, shared by
  every way a request can arrive. A request stored by hand with a future
  time would make the poll skip mail received before it.
- A message the connector cannot read is logged and reported, but not
  fetched again once a later message is stored.
