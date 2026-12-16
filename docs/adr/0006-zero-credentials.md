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
- M3: `ANTHROPIC_API_KEY` is the first registered credential, so the
  fixture clears it and `test_exported_credentials_are_ignored` has a case.
  `build_extractor` builds no client without it
  (`test_no_key_means_no_client`) and passes it to the client explicitly, so
  credentials the SDK could find elsewhere, such as a CLI login on disk, never
  switch on a live call (`test_key_is_passed_to_the_client_explicitly`).
- M5: the connector registry (`src/countersign/connectors/registry.py`)
  returns the mocks unless every variable of a service is set, and refuses a
  half-configured service by naming what is missing
  (`test_registry_uses_mocks_without_credentials`,
  `test_partial_configuration_is_refused_by_name_not_value`). The seven
  connector variables are in `CREDENTIAL_ENV_VARS`
  (`test_every_connector_variable_is_a_listed_credential`). The HTTP client
  ignores proxy and `.netrc` settings from the environment
  (`test_the_client_ignores_proxy_and_netrc_settings_from_the_environment`).
- M13: the three `COUNTERSIGN_OIDC_*` variables that switch the dashboard
  to Microsoft sign-in are in `CREDENTIAL_ENV_VARS`. With none set, people
  sign in with a key and the page says it is the demo mode
  (`test_without_single_sign_on_the_key_page_says_it_is_the_demo_mode`);
  some set is refused by name (`test_web_refuses_single_sign_on_half_set_up`).
  Every single sign-on test runs against a fake Microsoft that signs real
  tokens (`tests/fakes/oidc.py`).

## Known gaps

None known.
