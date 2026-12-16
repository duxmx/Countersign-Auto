import pytest

from countersign.auth import Role
from countersign.auth.keys import generate_key, hash_key, parse_prefix
from countersign.auth.principals import (
    BootstrapRefused,
    PrincipalNameRefused,
    bootstrap_admin,
    create_principal,
    deactivate_principal,
    get_api_key,
    get_api_key_by_prefix,
    get_principal,
    get_principal_by_name,
    issue_key,
    list_principals_with_keys,
    revoke_key,
    working_key_count,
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


@pytest.mark.parametrize("name", ["a", "reviewer-2", "jo.rivera", "svc_intake", "A1", "x" * 64])
def test_a_valid_name_is_accepted(db, principals, name):
    """Covers: M10-REQ-03b"""
    admin = principals["admin"].principal.name
    assert create_principal(db, name=name, role=Role.AUDITOR, actor=admin).name == name


@pytest.mark.parametrize(
    "name",
    ["", " ", "jo rivera", "-lead", ".hidden", "x" * 65, "admin\n", "rëviewer", "a'b", "admin-1 "],
)
def test_a_name_that_could_pass_for_another_is_refused(db, principals, name):
    """A name is printed in the dashboard and the audit log, so spaces,
    quotes, control and look-alike characters are refused.

    Covers: M10-REQ-03b"""
    admin = principals["admin"].principal.name
    before = db.execute("SELECT count(*) FROM principals").fetchone()[0]
    with pytest.raises(PrincipalNameRefused):
        create_principal(db, name=name, role=Role.AUDITOR, actor=admin)
    assert db.execute("SELECT count(*) FROM principals").fetchone()[0] == before


def test_bootstrap_applies_the_name_rule(db):
    """Covers: M10-REQ-03b"""
    with pytest.raises(PrincipalNameRefused):
        bootstrap_admin(db, name="root admin")
    assert db.execute("SELECT count(*) FROM principals").fetchone()[0] == 0


def test_a_name_in_use_is_refused_by_name_not_by_a_constraint_error(db, principals):
    """Covers: M10-REQ-03b"""
    admin = principals["admin"].principal.name
    with pytest.raises(PrincipalNameRefused, match="reviewer-1 already exists"):
        create_principal(db, name="reviewer-1", role=Role.AUDITOR, actor=admin)


def test_principals_and_keys_are_found_by_name_and_prefix(db, principals):
    """Covers: M10-REQ-02a"""
    reviewer = principals["reviewer"]
    assert get_principal_by_name(db, "reviewer-1") == reviewer.principal
    assert get_api_key_by_prefix(db, reviewer.key.prefix) == reviewer.key
    with pytest.raises(NotFoundError):
        get_principal_by_name(db, "nobody")
    with pytest.raises(NotFoundError):
        get_api_key_by_prefix(db, "00000000")


def test_the_listing_has_every_principal_with_every_key(db, principals):
    """Covers: M10-REQ-02a"""
    admin = principals["admin"].principal.name
    reviewer = principals["reviewer"]
    second = issue_key(db, reviewer.principal.id, actor=admin)
    revoke_key(db, reviewer.key.id, expected_version=reviewer.key.version, actor=admin)
    listing = {entry.principal.name: entry for entry in list_principals_with_keys(db)}
    assert list(listing) == ["admin-1", "agent-1", "reviewer-1", "auditor-1"]
    keys = listing["reviewer-1"].keys
    assert [k.prefix for k in keys] == [reviewer.key.prefix, second.key.prefix]
    assert keys[0].revoked_at is not None and keys[1].revoked_at is None


def test_working_keys_are_counted_without_the_revoked_ones(db, principals):
    """Covers: M10-REQ-05b"""
    admin = principals["admin"].principal.name
    reviewer = principals["reviewer"]
    issue_key(db, reviewer.principal.id, actor=admin)
    assert working_key_count(db, reviewer.principal.id) == 2
    revoke_key(db, reviewer.key.id, expected_version=reviewer.key.version, actor=admin)
    assert working_key_count(db, reviewer.principal.id) == 1
