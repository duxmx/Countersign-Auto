# M10: Principal and key management - Design

- **Status:** Shipped (frozen)

## Commands

```
python -m countersign principals list
python -m countersign principals add NAME --role {agent,reviewer,auditor,admin}
python -m countersign principals deactivate NAME
python -m countersign keys issue NAME
python -m countersign keys revoke PREFIX
```

Principals are named by name and keys by prefix: both are unique, and both
are what a person sees in the dashboard, the audit log and `principals
list`. Database IDs are never typed.

Each command opens the database, authenticates
`COUNTERSIGN_ADMIN_API_KEY`, calls one guarded operation, prints the result
and exits. The permission check is the operation's (`principal.manage`),
not the command's.

`principals list` prints one block per principal:

```
reviewer  reviewer  active
  key 3f9a1c2e  issued 2026-12-14 09:12 UTC
  key 77b0d41a  issued 2026-12-11 08:30 UTC  revoked 2026-12-14 09:13 UTC
```

## Code

| Layer | Adds |
|---|---|
| `db/` via `auth/principals.py` | `list_principals_with_keys`, `get_principal_by_name`, `get_api_key_by_prefix`; the name rule in `create_principal`, so `bootstrap_admin` gets it too |
| `operations.py` | `view_principals`, `find_principal`, `find_api_key`, all `principal.manage`; the lockout guards in `revoke_key` and `deactivate_principal` |
| `config.py` | `admin_api_key` from `COUNTERSIGN_ADMIN_API_KEY`, in `SECRET_ENV_VARS` and `secret_values()` |
| `__main__.py` | the `principals` and `keys` command groups; one wrapper that maps errors to exit codes; `SchemaTooNewError` handled for every command |

## The lockout guards (ADR-0017)

- `deactivate_principal`: refuse when the target is the acting principal.
- `revoke_key`: refuse when the key belongs to the acting principal and is
  its only unrevoked key.

Both run inside `transaction(conn)` around the check and the write, which
the data-layer call joins, so two revocations at once cannot both pass the
count. They raise a new `LockoutRefused(DataError)`.

Why these two are enough: an administrator's access ends only by
deactivation or by revoking its last key. Every such change is made by an
active administrator with a working key, which the guards stop from doing
either to itself. So whoever makes the last such change still has access.

They live in the operations layer, not the database, because only the
operations layer knows who is acting as a principal; the data layer takes
an actor name. The data layer is internal, so a raw call can still do it,
as it can every other operation's work.

## Errors and exit codes

| Raised | Exit | Message |
|---|---|---|
| `AuthenticationError`, no key | 2 | `error: set COUNTERSIGN_ADMIN_API_KEY to an administrator's key` / `error: invalid API key` |
| `PermissionDenied` | 2 | `error: ... use an administrator's key` |
| `SchemaTooNewError` | 2 | `error: database schema version N is newer than this code supports (M); upgrade the code` |
| `NotFoundError`, `ConflictError`, `LockoutRefused`, invalid or duplicate name, deactivated principal | 1 | the error's own message |

A duplicate name surfaces from SQLite as `IntegrityError` on the `UNIQUE`
constraint; `create_principal` turns it into a `DataError` naming the
principal, checked before the insert inside the same transaction.

## Alternatives rejected

- **Dashboard pages.** The browser would hold every key it issues, and the
  dashboard would need forms that create credentials. The command line
  prints a key once to the terminal of the person who asked.
- **The key as an argument** (`--key`). It would sit in shell history and
  be visible in the process list.
- **A trigger for the lockout rule.** The database does not know who is
  acting; a trigger could only count administrators, and could not tell a
  legitimate handover from a lockout.
- **"At least one other admin" instead of self-guards.** A lone
  administrator could then do nothing to itself, including rotating its
  own key. The self-guards allow rotation: issue a new key, then revoke
  the old one, which is no longer the last.
