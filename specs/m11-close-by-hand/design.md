# M11: Closing a request by hand - Design

- **Status:** Shipped (frozen)

## Operation

```python
@requires(Permission.REQUEST_CLOSE)
def close_request(conn, principal, request_id, *, expected_version, reason) -> VendorRequest
```

Inside one `transaction(conn)`:

1. Read the request. Not `in_review`: raise `CloseRefused` saying why.
2. Read its actions. Any in `pending`, `approved`, `executing` or
   `unknown`: raise `CloseRefused` naming each by reference (`A-0017`) and
   status.
3. `set_request_status(..., status=CLOSED, expected_version=...)`, with
   `{"closed_by_hand": true, "reason": ...}` in the audit detail, so the
   entry says why next to the existing `status` and `version`.

`CloseRefused` is a `DataError`, like `LockoutRefused`.

`rejected`, `executed` and `failed` are finished: nothing more will happen
to them, so they do not block.

## The proposal guard

`db/actions.propose_action` refuses when the request is `closed`, inside
the insert's transaction. In the data layer rather than the operations
layer, so both `ops.propose` and `ops.plan` get it, and so the guard holds
however the request was closed.

## Dashboard

- `POST /requests/{id}/closure`, fields `csrf`, `version`, `reason`.
  Behind the same session, CSRF and origin checks as the decision form.
- On success, 303 back to the request page, which shows it closed with
  the history entry.
- `CloseRefused`: the request page again, status 409, with the reason.
  `ConflictError`: 409 with the "changed after you opened it" message.
  A missing or over-long reason: 400.
- `request.html` shows, for a principal with `request.close` and a
  request in review: the blocking proposals if any, otherwise the form.

## Alternatives rejected

- **Close and reject the pending proposals in one step.** It would turn
  one click into several decisions, recorded as a side effect. Each
  rejection stays explicit, on the screen that shows the payload.
- **Close and leave approved actions to run.** An approved email would go
  out about a request the record says is closed.
- **Let the REST API close.** A close is a judgement on the whole case,
  like a decision, and the API does not judge (ADR-0016).
- **Give it to the admin role.** The admin manages identities, not cases,
  and holds no decision rights (ADR-0001).
