"""Roles and what each role is allowed to do.

Every user has exactly one role. This file is the ONLY place that says which
permissions a role has. To change who can do what, edit ROLE_PERMISSIONS.
"""

from enum import StrEnum


class Role(StrEnum):
    """The five user roles from the project README."""

    ADMIN = "admin"
    INVENTORY_MANAGER = "inventory_manager"
    WAREHOUSE_STAFF = "warehouse_staff"
    FINANCE_STAFF = "finance_staff"
    VIEWER = "viewer"


# Permissions are plain strings in the form "<resource>:<action>".
# Other services check these from the token, e.g. product-service checks "product:create".
ROLE_PERMISSIONS: dict[Role, set[str]] = {
    Role.ADMIN: {
        "user:read",
        "user:create",
        "user:update",
        "user:delete",
        "user:assign_role",
        "product:read",
        "product:create",
        "product:update",
        "product:delete",
        "inventory:read",
        "inventory:move",
        "warehouse:create",
        "warehouse:delete",
        "order:read",
        "order:create",
        "order:cancel",
        "supplier:read",
        "supplier:create",
        "supplier:update",
    },
    Role.INVENTORY_MANAGER: {
        "product:read",
        "product:create",
        "product:update",
        "inventory:read",
        "inventory:move",
        "warehouse:create",
        "order:read",
        "order:create",
        "order:cancel",
        "supplier:read",
        "supplier:create",
        "supplier:update",
    },
    Role.WAREHOUSE_STAFF: {
        "product:read",
        "inventory:read",
        "inventory:move",
        "order:read",
        "order:create",
        "supplier:read",
    },
    Role.FINANCE_STAFF: {"product:read", "inventory:read", "order:read", "supplier:read"},
    Role.VIEWER: {"product:read", "inventory:read", "order:read", "supplier:read"},
}


def get_permissions(role: str) -> list[str]:
    return sorted(ROLE_PERMISSIONS.get(role, set()))


def has_permission(role: str, permission: str) -> bool:
    """True if the role is allowed to do `permission`."""
    return permission in ROLE_PERMISSIONS.get(role, set())
