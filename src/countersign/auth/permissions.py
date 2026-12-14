"""The permission table: the only place a role is granted anything.

ADR-0001 rule 1: no role holds both ``action.propose`` and ``action.decide``.
The previous prototype gave ``admin`` both, so an agent holding an admin key
could approve its own proposals. Here ``admin`` manages principals and holds
neither. A test checks the rule over every role, so a future grant that
breaks it fails CI rather than review.

Grants live in code, not a database table, so changing one takes a reviewed
pull request rather than a quiet UPDATE.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from countersign.db.models import Principal


class Role(StrEnum):
    # Keep in step with the CHECK on principals.role (migration 0002).
    AGENT = "agent"
    REVIEWER = "reviewer"
    AUDITOR = "auditor"
    ADMIN = "admin"


class Permission(StrEnum):
    REQUEST_INGEST = "request.ingest"
    REQUEST_EXTRACT = "request.extract"
    REQUEST_ASSESS = "request.assess"
    # Close a request when its ticket is finished in the ticketing system (M6).
    REQUEST_TRACK = "request.track"
    # Close a request by hand, with a reason (M11, ADR-0018). A judgement on
    # the whole case, so a person's: the reviewer.
    REQUEST_CLOSE = "request.close"
    # Serve the MCP tool surface to a model (M7, ADR-0013). Only the agent
    # role holds it, so a person's key is never handed to a model.
    ASSISTANT_SERVE = "assistant.serve"
    ACTION_PROPOSE = "action.propose"
    ACTION_DECIDE = "action.decide"
    ACTION_EXECUTE = "action.execute"
    QUEUE_VIEW = "queue.view"
    AUDIT_VIEW = "audit.view"
    PRINCIPAL_MANAGE = "principal.manage"


ROLE_PERMISSIONS: Mapping[Role, frozenset[Permission]] = MappingProxyType(
    {
        # Execution only ever follows an approval; the database refuses to
        # execute anything else (M1), so the agent may carry it out.
        Role.AGENT: frozenset(
            {
                Permission.REQUEST_INGEST,
                Permission.REQUEST_EXTRACT,
                Permission.REQUEST_ASSESS,
                Permission.REQUEST_TRACK,
                Permission.ASSISTANT_SERVE,
                Permission.ACTION_PROPOSE,
                Permission.ACTION_EXECUTE,
                Permission.QUEUE_VIEW,
            }
        ),
        Role.REVIEWER: frozenset(
            {
                Permission.ACTION_DECIDE,
                Permission.REQUEST_CLOSE,
                Permission.QUEUE_VIEW,
                Permission.AUDIT_VIEW,
            }
        ),
        Role.AUDITOR: frozenset({Permission.QUEUE_VIEW, Permission.AUDIT_VIEW}),
        Role.ADMIN: frozenset(
            {Permission.PRINCIPAL_MANAGE, Permission.QUEUE_VIEW, Permission.AUDIT_VIEW}
        ),
    }
)


class PermissionDenied(Exception):
    """The principal's role does not grant the permission, or it is inactive."""

    def __init__(self, principal: str, permission: Permission) -> None:
        super().__init__(f"{principal} is not allowed {permission.value}")
        self.principal = principal
        self.permission = permission


def can(role: Role | str, permission: Permission) -> bool:
    """Whether ``role`` is granted ``permission``. An unknown role has nothing."""
    try:
        return permission in ROLE_PERMISSIONS[Role(role)]
    except ValueError:
        return False


def require(principal: Principal, permission: Permission) -> None:
    """Raise PermissionDenied unless ``principal`` is active and allowed."""
    if not principal.active or not can(principal.role, permission):
        raise PermissionDenied(principal.name, permission)
