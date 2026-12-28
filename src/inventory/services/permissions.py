"""Roles and rights, shared by the web pages, the API and the assistant.

Admin    everything, including people and warehouses
Manager  catalogue, purchase orders, imports and stock in every warehouse
Operator stock movements in the warehouses assigned to them
Viewer   reading and exporting
"""

from collections.abc import Iterable
from enum import StrEnum
from functools import cached_property

from django.contrib.auth.models import AnonymousUser, User
from django.core.exceptions import PermissionDenied

from inventory.models import Warehouse


class Role(StrEnum):
    """Names of the four groups."""

    ADMIN = "Admin"
    MANAGER = "Manager"
    OPERATOR = "Operator"
    VIEWER = "Viewer"


class Action(StrEnum):
    """Things a person may be allowed to do."""

    VIEW = "view"
    MOVE_STOCK = "move stock"
    ADJUST_STOCK = "adjust stock"
    MANAGE_CATALOGUE = "manage the catalogue"
    MANAGE_ORDERS = "manage purchase orders"
    IMPORT = "import files"
    VIEW_AUDIT = "read the audit log"
    MANAGE_PEOPLE = "manage people and warehouses"


GRANTS: dict[Role, frozenset[Action]] = {
    Role.VIEWER: frozenset({Action.VIEW}),
    Role.OPERATOR: frozenset({Action.VIEW, Action.MOVE_STOCK}),
    Role.MANAGER: frozenset(set(Action) - {Action.MANAGE_PEOPLE}),
    Role.ADMIN: frozenset(Action),
}


class Access:
    """What one person may do. Created once per request, so it reads the database once."""

    def __init__(self, user: User | AnonymousUser) -> None:
        self.user = user

    @cached_property
    def role(self) -> Role | None:
        """Highest role of the person, or None when they have none."""
        if not self.user.is_authenticated or not self.user.is_active:
            return None
        if self.user.is_superuser:
            return Role.ADMIN
        names = set(self.user.groups.values_list("name", flat=True))
        return next((role for role in Role if role in names), None)

    def can(self, action: Action) -> bool:
        """True when the role includes the action."""
        return self.role is not None and action in GRANTS[self.role]

    @cached_property
    def warehouse_ids(self) -> frozenset[int]:
        """Warehouses where the person may record movements."""
        if not self.can(Action.MOVE_STOCK):
            return frozenset()
        if self.role in {Role.ADMIN, Role.MANAGER}:
            return frozenset(Warehouse.objects.filter(is_active=True).values_list("pk", flat=True))
        return frozenset(
            Warehouse.objects.filter(is_active=True, access__user=self.user.pk or 0).values_list(
                "pk", flat=True
            )
        )

    def can_move_in(self, warehouse_id: int) -> bool:
        """True when the person may record movements in this warehouse."""
        return warehouse_id in self.warehouse_ids

    def require(self, action: Action) -> None:
        """Raise when the action is not allowed."""
        if not self.can(action):
            raise PermissionDenied(f"Your role does not allow you to {action}.")

    def require_warehouses(self, warehouse_ids: Iterable[int]) -> None:
        """Raise when one of the warehouses is not assigned to the person."""
        if not all(self.can_move_in(pk) for pk in warehouse_ids):
            raise PermissionDenied("This warehouse is not assigned to you.")

    # Shortcuts for templates.
    @property
    def moves_stock(self) -> bool:
        """May record movements in the warehouses assigned to them."""
        return self.can(Action.MOVE_STOCK)

    @property
    def adjusts_stock(self) -> bool:
        """May correct a quantity after a count."""
        return self.can(Action.ADJUST_STOCK)

    @property
    def manages_catalogue(self) -> bool:
        """May add and change products, categories and suppliers."""
        return self.can(Action.MANAGE_CATALOGUE)

    @property
    def manages_orders(self) -> bool:
        """May create and send purchase orders."""
        return self.can(Action.MANAGE_ORDERS)

    @property
    def imports(self) -> bool:
        """May import files."""
        return self.can(Action.IMPORT)

    @property
    def reads_audit(self) -> bool:
        """May read the audit log."""
        return self.can(Action.VIEW_AUDIT)

    @property
    def manages_people(self) -> bool:
        """May manage people and warehouses."""
        return self.can(Action.MANAGE_PEOPLE)
