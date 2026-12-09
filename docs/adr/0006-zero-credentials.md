# ADR-0006: The system runs and is tested with zero credentials

- **Status:** Accepted
- **Date:** 2026-12-09
- **Traces to:** JD-R1, JD-R2

## Context

Reviewers, CI and the test suite have no API keys. If the demo path differs
from the production path, the tests prove nothing about production code. The
previous prototype held this on machines without credentials, but a developer
with real keys exported got live network calls from its tests.

## Decision

Every integration has a mock with the same interface, chosen automatically
when its credentials are absent. Every variable that can enable a live
service is listed in `config.CREDENTIAL_ENV_VARS`, and the test suite clears
that list before every test.

## Consequences

Each new integration costs a mock and a registry entry, and real connectors
are not exercised by the suite; the README must say so plainly.

## Enforced by

- `tests/conftest.py` autouse fixture `_no_credentials` (M0).
- `test_every_external_variable_read_by_config_is_a_listed_credential` (M0).
- CI defines no secrets (`.github/workflows/ci.yml`, M0).
- Planned in M5: `test_registry_uses_mocks_without_credentials`.

## Known gaps

None known.
