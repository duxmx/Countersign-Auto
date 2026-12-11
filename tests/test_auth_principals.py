import pytest

from countersign.auth import Role
from countersign.auth.keys import generate_key, hash_key, parse_prefix
from countersign.auth.principals import (
    BootstrapRefused,
    bootstrap_admin,
    create_principal,
    deactivate_principal,
    get_api_key,
    get_principal,
    issue_key,
    revoke_key,
)
from countersign.db import ConflictError, DataError, NotFoundError, list_audit


def _dump(db):
    """Every value in every table, as one string."""
    tables = [r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    cells = []
    for table in tables:
        for row in db.execute(f"SELECT * FROM {table}"):
            cells.extend(str(v) for v in tuple(row))
    return "\n".join(cells)


def test_generated_keys_are_unique_and_well_formed():
    """Covers: M2-REQ-01"""
    keys = {generate_key()[0] for _ in range(100)}
    assert len(keys) == 100
    for key in keys:
        assert parse_prefix(key) == key.split("_")[1]


@pytest.mark.parametrize(
    "bad", ["", "cs_", "cs_1234abcd_short", "xx_1234abcd_" + "a" * 43, "cs_ZZZZZZZZ_" + "a" * 43]
)
def test_malformed_keys_have_no_prefix(bad):
    """Covers: M2-REQ-02b"""
    assert parse_prefix(bad) is None


def test_bootstrap_creates_an_admin_with_a_key(db):
    """Covers: M2-REQ-06a"""
    issued = bootstrap_admin(db, name="root")
    assert issued.principal.role == Role.ADMIN
    assert issued.key.principal_id == issued.principal.id
    assert [e.action for e in list_audit(db)] == ["principal.created", "api_key.issued"]


def test_bootstrap_is_refused_once_anyone_exists(db):
    """Bootstrap cannot be used to mint a second administrator.

    Covers: M2-REQ-06a
    """
    bootstrap_admin(db, name="root")
    with pytest.raises(BootstrapRefused):
        bootstrap_admin(db, name="second-root")
    assert db.execute("SELECT count(*) FROM principals").fetchone()[0] == 1


def test_raw_key_is_never_stored(db, principals):
    """Only the hash and the prefix reach the database or the audit log.

    Covers: M2-REQ-01a, M2-REQ-06b, ADR-0010
    """
    everything = _dump(db)
    for issued in principals.values():
        assert issued.raw_key not in everything
        assert hash_key(issued.raw_key) in everything
        assert issued.raw_key not in repr(issued)
    key_events = [e for e in list_audit(db) if e.action == "api_key.issued"]
    assert {e.detail["prefix"] for e in key_events} == {i.key.prefix for i in principals.values()}


def test_principal_can_hold_several_keys(db, principals):
    """Covers: M2-REQ-01b"""
    reviewer = principals["reviewer"].principal
    second = issue_key(db, reviewer.id, actor="admin-1")
    assert second.key.principal_id == reviewer.id
    assert second.raw_key != principals["reviewer"].raw_key


def test_revoked_key_stays_in_the_database(db, principals):
    """Covers: M2-REQ-06b, M2-REQ-06c"""
    key = principals["agent"].key
    revoked = revoke_key(db, key.id, expected_version=key.version, actor="admin-1")
    assert revoked.revoked_at is not None
    assert revoked.version == key.version + 1
    assert get_api_key(db, key.id) == revoked
    assert list_audit(db, entity_type="api_key", entity_id=key.id)[-1].action == "api_key.revoked"


def test_stale_or_repeated_revoke_is_a_conflict(db, principals):
    """Covers: M2-REQ-06b, ADR-0003"""
    key = principals["agent"].key
    revoked = revoke_key(db, key.id, expected_version=key.version, actor="admin-1")
    with pytest.raises(ConflictError):
        revoke_key(db, key.id, expected_version=key.version, actor="admin-1")
    with pytest.raises(ConflictError, match="state"):
        revoke_key(db, key.id, expected_version=revoked.version, actor="admin-1")
    with pytest.raises(NotFoundError):
        revoke_key(db, 999, expected_version=1, actor="admin-1")


def test_deactivated_principal_stays_in_the_database(db, principals):
    """Covers: M2-REQ-06b, M2-REQ-06c"""
    agent = principals["agent"].principal
    gone = deactivate_principal(db, agent.id, expected_version=agent.version, actor="admin-1")
    assert not gone.active
    assert get_principal(db, agent.id) == gone
    with pytest.raises(ConflictError):
        deactivate_principal(db, agent.id, expected_version=agent.version, actor="admin-1")
    with pytest.raises(DataError, match="deactivated"):
        issue_key(db, agent.id, actor="admin-1")


def test_new_principal_is_audited_with_its_creator(db, principals):
    """Covers: M2-REQ-06b"""
    p = create_principal(db, name="carol", role=Role.AUDITOR, actor="admin-1")
    entry = list_audit(db, entity_type="principal", entity_id=p.id)[0]
    assert entry.actor == "admin-1"
    assert entry.detail == {"name": "carol", "role": "auditor"}


def test_unknown_role_is_refused_before_the_database(db):
    """Covers: M2-REQ-03c"""
    with pytest.raises(ValueError):
        create_principal(db, name="eve", role="superuser", actor="root")
