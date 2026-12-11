# M5: Email and ticketing connectors - Tasks

One or more commits per task, each pushed. Tick a task in the commit that
completes it.

- [x] **M5-T01** `retry.py`: retry policy, backoff with jitter,
      `Retry-After` handling (M5-REQ-03a, M5-REQ-03b)
- [x] **M5-T02** `logs.py`: JSON formatter, redaction, `configure_logging`;
      log failed authentication and extractor fallback (M5-REQ-05)
- [x] **M5-T03** Connector models, errors, protocols and mocks, with the
      contract tests run against the mocks (M5-REQ-01, M5-REQ-04a)
- [x] **M5-T04** `HttpService`: classification by idempotency, retries,
      per-attempt logging, single send point (M5-REQ-03c to M5-REQ-03f,
      M5-REQ-04)
- [x] **M5-T05** ServiceNow connector and emulator, with idempotency-key
      recovery (M5-REQ-03e, M5-REQ-06a, M5-REQ-06c)
- [x] **M5-T06** Graph connector and emulator, with token cache and
      pagination (M5-REQ-06b, M5-REQ-06c)
- [x] **M5-T07** Registry and credential variables (M5-REQ-02)
- [ ] **M5-T08** `poll_inbox` operation (M5-REQ-07)
- [ ] **M5-T09** Docs: ADR-0011, ADR-0002, ADR-0006 and ADR-0010 evidence,
      traceability, README (M5-REQ-06d)
