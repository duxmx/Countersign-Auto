"""Every endpoint against every role, judged by the permission table
(M9-REQ-01d)."""

from __future__ import annotations

import pytest
from fakes.api import assert_problem, bearer
from fakes.web import planned
from starlette.testclient import TestClient

from countersign.auth.permissions import Permission, Role, can
from countersign.config import Settings
from countersign.web import create_app

# (method, path, permission). Paths name records the fixture creates.
ENDPOINTS = [
    ("GET", "/api/v1/monitor", Permission.QUEUE_VIEW),
    ("GET", "/api/v1/requests?status=in_review", Permission.QUEUE_VIEW),
    ("GET", "/api/v1/requests/1", Permission.QUEUE_VIEW),
    ("GET", "/api/v1/actions?status=pending", Permission.QUEUE_VIEW),
    ("GET", "/api/v1/actions/1", Permission.QUEUE_VIEW),
    ("GET", "/api/v1/queue", Permission.QUEUE_VIEW),
    ("GET", "/api/v1/audit", Permission.AUDIT_VIEW),
]


@pytest.fixture
def client(db, tmp_path, principals):
    planned(db, principals["agent"].principal, 1)
    with TestClient(create_app(Settings(db_path=tmp_path / "countersign.db"))) as client:
        yield client


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize(("method", "path", "permission"), ENDPOINTS)
def test_each_role_gets_what_the_table_grants(client, principals, role, method, path, permission):
    """Covers: M9-REQ-01d"""
    response = client.request(method, path, headers=bearer(principals[role.value]))
    if can(role, permission):
        assert response.status_code == 200, response.text
    else:
        assert permission.value in assert_problem(response, 403)["detail"]
