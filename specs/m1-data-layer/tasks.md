# M1: Data layer - Tasks

One or more commits per task, each pushed. Tick a task in the commit that
completes it.

- [x] **M1-T01** `connect()`, `transaction()`, `migrate()` with
      `user_version`; migration 0001 with all three tables, indexes, triggers
      and CHECK constraints; schema tests (M1-REQ-01)
- [x] **M1-T02** Audit log: `append_audit()`, `list_audit()`; trigger tests
      for UPDATE and DELETE (M1-REQ-04a, 04b)
- [x] **M1-T03** Requests: `ingest_request()` (idempotent, audited),
      `get_request()`, `set_request_status()` (version-checked); errors module
      (M1-REQ-02, M1-REQ-03a, 03c, 03e, M1-REQ-04c, 04d)
- [x] **M1-T04** Actions: `propose_action()`, `decide_action()`,
      `mark_executed()`, all version-checked and audited; self-approval and
      consistency CHECK tests (M1-REQ-03a, 03c, 03e, M1-REQ-06)
- [x] **M1-T05** Concurrency proof: the threaded race test and the UPDATE
      scan test (M1-REQ-03b, 03d)
- [ ] **M1-T06** Approval queue: `list_pending_actions()` and the
      `EXPLAIN QUERY PLAN` test (M1-REQ-05)
- [ ] **M1-T07** Docs: `Enforced by` in ADR-0001 to ADR-0004, ADR-0004 known
      gap, `docs/traceability.md`, README status
