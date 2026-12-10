"""Roles and what each role is allowed to do.

Every user has exactly one role. This file is the ONLY place that says which
permissions a role has. To change who can do what, edit ROLE_PERMISSIONS.
"""

from enum import StrEnum


class Role(StrEnum):
    """The three user roles: admin oversees, suppliers sell, customers buy."""

    ADMIN = "admin"
    SUPPLIER = "supplier"  # owns warehouses and products, moves stock, ships orders
    CUSTOMER = "customer"  # places and tracks their own orders


# Permissions are plain strings in the form "<resource>:<action>".
# Other services check these from the token, e.g. product-service checks "product:create".
# For suppliers and customers, "own data only" is enforced by each service with a
# MongoDB filter on the user's id (e.g. owner_id = me); admin has no such filter.
ROLE_PERMISSIONS: dict[Role, set[str]] = {
    Role.ADMIN: {
        "user:read",
        "user:create",
        "user:update",
        "user:delete",
        "user:assign_role",
        "category:manage",
        "product:read",
        "product:create",
        "product:update",
        "product:delete",
        "warehouse:create",
        "warehouse:delete",
        "inventory:read",
        "inventory:move",
        "inventory:availability",
        "order:read",
        "order:create",
        "order:cancel",
        "order:update_status",
        "supplier:read",
        "supplier:create",
        "supplier:update",
        "supplier:delete",
    },
    Role.SUPPLIER: {
        "product:read",
        "product:create",
        "product:update",
        "product:delete",
        "warehouse:create",
        "warehouse:delete",
        "inventory:read",
        "inventory:move",
        "inventory:availability",
        "order:read",
        "order:update_status",
        "supplier:read",
        "supplier:create",
        "supplier:update",
        "supplier:delete",
    },
    Role.CUSTOMER: {
        "product:read",
        "inventory:read",  # see warehouses and stock to choose where to buy
        "inventory:availability",
        "order:read",
        "order:create",
        "order:cancel",
        "supplier:read",
    },
}


def get_permissions(role: str) -> list[str]:
    return sorted(ROLE_PERMISSIONS.get(role, set()))


def has_permission(role: str, permission: str) -> bool:
    """True if the role is allowed to do `permission`."""
    return permission in ROLE_PERMISSIONS.get(role, set())
