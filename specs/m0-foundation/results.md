# M0: Foundation - Results

Written 2026-12-11, after the work and before the pull request.

## Outcome

| Requirement | Met? | Evidence |
|---|---|---|
| M0-REQ-01 Runnable skeleton | yes | `src/countersign/`, `test_package_exposes_a_semantic_version`; a fresh clone from GitHub installs and passes all checks |
| M0-REQ-02 Configuration with safe defaults | yes | `config.Settings`, `test_settings_need_no_credentials`, `test_behaviour_settings_come_from_the_environment` |
| M0-REQ-03 Credential-free tests | yes, mechanism only | `_no_credentials` fixture and the guard test. The credential list is empty until M3, so `test_exported_credentials_are_ignored` has no cases yet and is reported as skipped |
| M0-REQ-04 Continuous integration | yes | GitHub Actions: lint, test (Python 3.11) and test (Python 3.13) all green on the branch |
| M0-REQ-05 Decisions before code | yes | `docs/adr/` ADR-0001 to ADR-0009 |
| M0-REQ-06 Documentation and flow | yes | `README.md`, `CLAUDE.md`, `.github/pull_request_template.md` |
| M0-T06 Branch protection | **deferred** | GitHub enforces branch protection on private repositories only on paid plans. Revisit when the repository goes public |

## Where the plan changed, and why

- **The credential guard enforces a rule, not a list.** The design said the
  guard would scan for credential-like names. With no integrations yet, any
  list of prefixes would be guesswork, so the guard instead enforces a
  namespace rule: configuration reads `COUNTERSIGN_*` for its own behaviour,
  and any other variable is external and must be listed. Verified by
  temporarily reading an unlisted `JIRA_API_TOKEN`: the guard failed and named
  it.
- **ADR-0009's context was reworded before merge** to argue for planning
  first on its own merits. The decision itself did not change.
- **Branch protection moved from done to deferred** (see above).

## What was learned

- Python 3.13 was never available locally; the first CI run was its first
  check. Keeping a version in the matrix that no developer machine runs is
  exactly what CI is for.
- Pushing the plan before the code made the order of intent and work visible
  in the history: the plan commit precedes every implementation commit on
  GitHub.

## Known gaps carried forward

- Branch protection on `main` (M0-T06), until the repository is public.
- REQ-03's per-variable test activates only when M3 adds the first credential.
