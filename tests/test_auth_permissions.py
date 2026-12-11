import re

import pytest

from countersign.auth import ROLE_PERMISSIONS, Permission, PermissionDenied, Role, can, require
from countersign.db import Principal


def _principal(role, active=True):
    return Principal(
        id=1, name="p", role=role, active=active, version=1, created_at="t", updated_at="t"
    )


@pytest.mark.parametrize("role", list(Role))
def test_no_role_can_both_propose_and_decide(role):
    """ADR-0001 rule 1, checked for every role that exists.

    Covers: M2-REQ-03b, ADR-0001
    """
    granted = ROLE_PERMISSIONS[role]
    assert not {Permission.ACTION_PROPOSE, Permission.ACTION_DECIDE} <= granted


def test_every_role_is_in_the_table():
    """Covers: M2-REQ-03a"""
    assert set(ROLE_PERMISSIONS) == set(Role)


def test_every_permission_is_granted_to_someone():
    """A permission nobody holds is dead code or a missing grant.

    Covers: M2-REQ-03a
    """
    granted = set().union(*ROLE_PERMISSIONS.values())
    assert granted == set(Permission)


def test_table_cannot_be_changed_at_run_time():
    """Covers: M2-REQ-03a"""
    with pytest.raises(TypeError):
        ROLE_PERMISSIONS[Role.ADMIN] = frozenset(Permission)  # type: ignore[index]


def test_roles_match_the_database_check(db):
    """The Role enum and the CHECK on principals.role list the same roles.

    Covers: M2-REQ-03c
    """
    sql = db.execute("SELECT sql FROM sqlite_master WHERE name = 'principals'").fetchone()[0]
    in_list = re.search(r"role\s+IN\s*\(([^)]*)\)", sql).group(1)
    assert set(re.findall(r"'([^']+)'", in_list)) == {r.value for r in Role}


def test_can_answers_from_the_table():
    """Covers: M2-REQ-03a"""
    assert can(Role.REVIEWER, Permission.ACTION_DECIDE)
    assert not can(Role.AGENT, Permission.ACTION_DECIDE)
    assert not can("superuser", Permission.QUEUE_VIEW)


def test_require_refuses_a_missing_permission():
    """Covers: M2-REQ-04c"""
    with pytest.raises(PermissionDenied, match=r"action\.decide"):
        require(_principal("agent"), Permission.ACTION_DECIDE)
    require(_principal("reviewer"), Permission.ACTION_DECIDE)


def test_require_refuses_an_inactive_principal():
    """Covers: M2-REQ-02b"""
    with pytest.raises(PermissionDenied):
        require(_principal("reviewer", active=False), Permission.ACTION_DECIDE)
