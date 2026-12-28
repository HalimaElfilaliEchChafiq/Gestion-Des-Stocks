"""Audit trail for everything that is not a stock movement."""

from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.db.models import Model

from inventory.models import AuditEntry

LABEL_LENGTH = 160


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


def snapshot(obj: Model, fields: Iterable[str]) -> dict[str, Any]:
    """Current values of the given fields, ready for JSON."""
    return {name: _plain(getattr(obj, name)) for name in fields}


def difference(before: dict[str, Any], after: dict[str, Any]) -> dict[str, list[Any]]:
    """Fields that changed, as `[old, new]`."""
    return {
        name: [before.get(name), value]
        for name, value in after.items()
        if before.get(name) != value
    }


def record(
    actor: User | None, action: str, obj: Model, changes: dict[str, Any] | None = None
) -> AuditEntry:
    """Add one line to the audit trail."""
    return AuditEntry.objects.create(
        actor=actor,
        action=action,
        object_type=str(obj._meta.verbose_name),
        object_id=str(obj.pk),
        object_label=str(obj)[:LABEL_LENGTH],
        changes=changes or {},
    )
