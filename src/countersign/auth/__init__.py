"""Authentication and permissions (ADR-0001, ADR-0010)."""

from __future__ import annotations

from countersign.auth.permissions import (
    ROLE_PERMISSIONS,
    Permission,
    PermissionDenied,
    Role,
    can,
    require,
)

__all__ = [
    "ROLE_PERMISSIONS",
    "Permission",
    "PermissionDenied",
    "Role",
    "can",
    "require",
]
