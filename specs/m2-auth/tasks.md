# M2: Auth and permissions - Tasks

One or more commits per task, each pushed. Tick a task in the commit that
completes it.

- [x] **M2-T01** Migration 0002: `principals`, `api_keys`, CHECK on role,
      trigger against renaming or re-roling; schema tests (M2-REQ-01c,
      M2-REQ-03c)
- [x] **M2-T02** `permissions.py`: roles, permissions, the table, `can()` and
      `require()`; the rule-1 test over every role (M2-REQ-03)
- [x] **M2-T03** `keys.py` and principal management: bootstrap, create,
      issue, revoke, deactivate; versioned and audited (M2-REQ-01, M2-REQ-06)
- [x] **M2-T04** `authenticate()` with uniform refusal and constant-time
      comparison (M2-REQ-02)
- [ ] **M2-T05** `operations.py` with `@requires`; declaration test, the
      operation-by-role matrix, actor test (M2-REQ-04)
- [ ] **M2-T06** Self-approval tests above the database floor (M2-REQ-05)
- [ ] **M2-T07** Docs: ADR-0001 and ADR-0010 `Enforced by`, ADR index,
      traceability, README
