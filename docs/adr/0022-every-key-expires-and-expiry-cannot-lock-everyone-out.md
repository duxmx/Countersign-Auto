# ADR-0022: Every key expires, and expiry cannot lock everyone out

- **Status:** Accepted
- **Date:** 2026-12-16
- **Traces to:** JD-R5, JD-P4
- **Supersedes in part:** ADR-0017 (how an administrator's access can end)

## Context

A key worked until an administrator revoked it (ADR-0010). A copy left in
a script, a shell history or someone's notes stayed good for as long as
nobody noticed it. A credential for software should have a lifetime, so a
forgotten copy stops working by itself.

Expiry collides with ADR-0017. That decision keeps at least one
administrator able to act, by refusing the two changes that take a
principal's own access away, and it says an administrator's access ends
only by deactivation or by losing its last key. Time is a third way, and
it is nobody's act, so no rule about who may do what can refuse it. When
the only administrator's key expires, nobody can issue a new one, and
`init` refuses to run once a principal exists. Without an answer, expiry
would trade a forgotten key for a dead installation.

## Decision

1. **Every key expires.** A key is issued with a lifetime of 1 to 365
   days, 90 unless the issuer says otherwise. There is no everlasting key,
   for software or for administrators.
2. **The expiry is fixed for life.** The schema refuses a key without one
   and a trigger refuses any change to one. Renewing means issuing a new
   key, so a leaked copy is never extended along with the original.
3. **Expired means it does not work,** everywhere a key is checked, with
   the same answer to the caller as any other bad key. A dashboard session
   opened with a key ends when the key does.
4. **Working means not revoked and not expired.** ADR-0017's rule counts
   working keys, so an expired key beside the last working one is not a
   second way in.
5. **Recovery restores a known administrator when none can act.**
   `keys recover <name>` issues a key without a key to act under. It works
   only while no active administrator holds a working key, and only for a
   principal that is already an active administrator. The check and the
   issue are one transaction. The audit log records it under an actor name
   no principal can have.

## Consequences

Rotation becomes routine instead of optional: an agent's key has to be
replaced at least once a year, and by default once a quarter. A scheduled
agent whose key expires stops until it has a new one.

ADR-0017's guarantee changes shape. No principal can take away its own
access, as before. Access can now also lapse with time, and when it has
lapsed for every administrator, recovery brings one back.

Recovery needs no secret, only the ability to run the command against the
database file. Anyone who can do that can already edit the database
directly, with no audit entry. The command is narrower than that access:
it cannot run while an administrator could object, cannot create a
principal, cannot raise anyone's role, and always leaves a record.

Upgrading gives every existing key 90 days from the upgrade, not from its
issue date, so an old installation does not lose its keys on the spot.

## Alternatives rejected

- **Administrator keys never expire.** The most powerful key would be the
  only everlasting one.
- **Let `init` run again when every administrator key has expired.** It
  would mint a new administrator nobody approved, instead of restoring one
  somebody did.
- **Extend a key in place.** Every copy of it would be extended too.
- **A scheduled job that revokes expired keys.** The check at use is exact
  and the row already says when; a job would be one more thing to run.

## Enforced by

- Migration `0009_key_expiry.sql`: `expires_at` is `NOT NULL`, and the
  trigger `api_keys_expiry_is_fixed` refuses a change.
- `issue_key`, `authenticate_key`, `working_key_count` and
  `recover_admin_key` in `src/countersign/auth/principals.py`;
  `current_session` in `src/countersign/auth/sessions.py`; `revoke_key`
  in `src/countersign/operations.py`.
- Tests in `tests/test_key_expiry.py`, among them:
  `test_the_database_refuses_a_key_with_no_expiry`,
  `test_the_database_refuses_any_change_to_an_expiry`,
  `test_a_key_works_until_its_expiry_and_not_from_it`,
  `test_a_session_ends_when_its_key_expires`,
  `test_an_expired_key_is_not_a_second_way_in`,
  `test_recovery_is_refused_while_an_administrator_key_works`,
  `test_recovery_restores_an_administrator_once_every_admin_key_has_expired`,
  `test_recovery_issues_only_to_an_active_administrator` and
  `test_a_failed_recovery_leaves_no_key_behind`, with one test per entry
  point that an expired key is refused there.

## Known gaps

- Nothing warns anyone before a key expires. `principals list` marks a key
  within 14 days of its expiry; nobody is told unless they look.
- Expiry trusts the machine's clock, as session expiry does. A clock set
  back makes an expired key work again until it is corrected.
- Recovery is only as protected as the database file. This project runs
  locally and relies on the operating system's file permissions.
- The lifetime is chosen per key on the command line. There is no policy
  that sets it per role or caps it below a year.
