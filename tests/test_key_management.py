"""Managing principals and keys without locking everyone out (M10, ADR-0017)."""

from __future__ import annotations

import contextlib

import pytest

from countersign import operations as ops
from countersign.auth import Role
from countersign.auth.principals import (
    AuthenticationError,
    LockoutRefused,
    authenticate,
    get_api_key,
    get_principal,
)
from countersign.db import DataError, list_audit


def works(db, issued) -> bool:
    try:
        authenticate(db, issued.raw_key)
    except AuthenticationError:
        return False
    return True


def an_admin_key_works(db, *issued) -> bool:
    return any(works(db, i) and authenticate(db, i.raw_key).role == Role.ADMIN for i in issued)


def second_admin(db, principals):
    admin = principals["admin"].principal
    other = ops.create_principal(db, admin, name="admin-2", role=Role.ADMIN)
    return ops.issue_key(db, admin, other.id)


def test_an_administrator_cannot_deactivate_itself(db, principals):
    """Covers: M10-REQ-05a"""
    admin = principals["admin"]
    with pytest.raises(LockoutRefused, match="cannot deactivate itself"):
        ops.deactivate_principal(
            db, admin.principal, admin.principal.id, expected_version=admin.principal.version
        )
    assert get_principal(db, admin.principal.id).active
    assert works(db, admin)


def test_an_administrator_cannot_revoke_its_last_key(db, principals):
    """Covers: M10-REQ-05b"""
    admin = principals["admin"]
    with pytest.raises(LockoutRefused, match="last working key"):
        ops.revoke_key(db, admin.principal, admin.key.id, expected_version=admin.key.version)
    assert get_api_key(db, admin.key.id).revoked_at is None
    assert works(db, admin)


def test_an_administrator_can_rotate_its_own_key(db, principals):
    """Issue a new key, then revoke the old one, which is no longer the last.

    Covers: M10-REQ-04c, M10-REQ-05b
    """
    old = principals["admin"]
    new = ops.issue_key(db, old.principal, old.principal.id)
    ops.revoke_key(db, old.principal, old.key.id, expected_version=old.key.version)
    assert works(db, new) and not works(db, old)
    with pytest.raises(LockoutRefused):
        ops.revoke_key(db, new.principal, new.key.id, expected_version=new.key.version)


def test_revoking_two_own_keys_in_turn_stops_at_the_last(db, principals):
    """Covers: M10-REQ-05b, M10-REQ-05c"""
    first = principals["admin"]
    second = ops.issue_key(db, first.principal, first.principal.id)
    ops.revoke_key(db, first.principal, second.key.id, expected_version=second.key.version)
    with pytest.raises(LockoutRefused):
        ops.revoke_key(db, first.principal, first.key.id, expected_version=first.key.version)
    assert works(db, first)


def test_one_administrator_can_remove_another(db, principals):
    """The guards stop self-harm only: a handover between administrators
    still works, and whoever makes it keeps access.

    Covers: M10-REQ-05d
    """
    first = principals["admin"]
    other = second_admin(db, principals)
    ops.revoke_key(db, other.principal, first.key.id, expected_version=first.key.version)
    assert not works(db, first) and works(db, other)
    current = get_principal(db, first.principal.id)
    ops.deactivate_principal(db, other.principal, current.id, expected_version=current.version)
    assert an_admin_key_works(db, first, other)


@pytest.mark.parametrize(
    "sequence",
    [
        "deactivate-self",
        "revoke-own-only-key",
        "each-revokes-the-other",
        "each-deactivates-the-other",
        "revoke-other-then-own",
    ],
)
def test_no_sequence_leaves_no_working_administrator_key(db, principals, sequence):
    """Each sequence tries to end with no administrator able to act. Every
    step that would do it is refused, and an administrator key still works.

    Covers: M10-REQ-05d
    """
    a = principals["admin"]
    b = second_admin(db, principals)

    def acting(by):
        """The principal behind ``by``'s key, as every entry point finds it,
        or None when the key no longer works."""
        try:
            return authenticate(db, by.raw_key)
        except AuthenticationError:
            return None

    def revoke(by, target):
        if (me := acting(by)) is None:
            return
        key = get_api_key(db, target.key.id)
        with contextlib.suppress(DataError):
            ops.revoke_key(db, me, key.id, expected_version=key.version)

    def deactivate(by, target):
        if (me := acting(by)) is None:
            return
        p = get_principal(db, target.principal.id)
        with contextlib.suppress(DataError):
            ops.deactivate_principal(db, me, p.id, expected_version=p.version)

    if sequence == "deactivate-self":
        deactivate(a, a)
        deactivate(b, b)
    elif sequence == "revoke-own-only-key":
        revoke(a, a)
        revoke(b, b)
    elif sequence == "each-revokes-the-other":
        revoke(a, b)
        revoke(b, a)
    elif sequence == "each-deactivates-the-other":
        deactivate(a, b)
        deactivate(b, a)
    elif sequence == "revoke-other-then-own":
        revoke(a, b)
        revoke(a, a)
    assert an_admin_key_works(db, a, b)


def test_a_refused_lockout_writes_nothing(db, principals):
    """Covers: M10-REQ-05c"""
    admin = principals["admin"]
    before = len(list_audit(db))
    with pytest.raises(LockoutRefused):
        ops.revoke_key(db, admin.principal, admin.key.id, expected_version=admin.key.version)
    with pytest.raises(LockoutRefused):
        ops.deactivate_principal(
            db, admin.principal, admin.principal.id, expected_version=admin.principal.version
        )
    assert len(list_audit(db)) == before


def test_the_listing_shows_prefixes_and_never_a_hash(db, principals):
    """Covers: M10-REQ-02b"""
    listing = ops.view_principals(db, principals["admin"].principal)
    text = repr(listing)
    for issued in principals.values():
        assert issued.key.prefix in text
        assert issued.raw_key not in text
        assert get_api_key(db, issued.key.id).key_hash not in text
