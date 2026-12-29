"""The only place where stock changes.

Every function adds lines to the ledger and updates the derived `StockLevel` in one database
transaction. The level row is locked first, so two people who sell the last piece at the same time
are served one after the other: the second one sees the new quantity and is refused.
"""

import hashlib
import json
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, QuerySet, Sum, Window
from django.db.models.functions import Coalesce
from django.utils import timezone

from inventory.metrics import MOVEMENTS, REFUSED_MOVEMENTS
from inventory.models import (
    LedgerRequest,
    Product,
    PurchaseOrderLine,
    StockLevel,
    StockMovement,
    Warehouse,
)

Kind = StockMovement.Kind
MAX_QUANTITY = 1_000_000


class InsufficientStockError(ValidationError):
    """The warehouse holds fewer pieces than requested."""

    def __init__(self, available: int, requested: int) -> None:
        self.available = available
        self.requested = requested
        super().__init__(
            f"Only {available} left, {requested} requested." if available else "Just sold. 0 left."
        )


class RepeatedKeyError(ValidationError):
    """The key of an earlier request came back with another content."""

    def __init__(self) -> None:
        super().__init__("This request key was already used for something else.")


@dataclass(frozen=True, slots=True)
class Details:
    """Who, when and why. Shared by every movement."""

    user: User
    occurred_at: datetime | None = None
    reason: str = ""
    reference: str = ""
    request_key: str | None = None


@dataclass(frozen=True, slots=True)
class LedgerMismatch:
    """A stock level that differs from the sum of its movements."""

    product_id: int
    warehouse_id: int
    level: int
    ledger: int


def _check_quantity(quantity: int) -> None:
    if not 0 < quantity <= MAX_QUANTITY:
        raise ValidationError(f"Enter a quantity between 1 and {MAX_QUANTITY:,}.")


def _check_time(moment: datetime | None) -> None:
    if moment is not None and moment > timezone.now():
        raise ValidationError("A movement cannot take place in the future.")


def _lock(product_id: int, warehouse_ids: Sequence[int]) -> dict[int, StockLevel]:
    """Lock the levels in a fixed order, so that two opposite transfers cannot block each other."""
    StockLevel.objects.bulk_create(
        [StockLevel(product_id=product_id, warehouse_id=pk) for pk in sorted(warehouse_ids)],
        ignore_conflicts=True,
    )
    levels = (
        StockLevel.objects.select_for_update()
        .filter(product_id=product_id, warehouse_id__in=warehouse_ids)
        .order_by("warehouse_id")
    )
    return {level.warehouse_id: level for level in levels}


def _printable(text: str) -> str:
    """Text without control characters: a line of the ledger can never be corrected later."""
    visible = "".join(letter if letter.isprintable() else " " for letter in text)
    return " ".join(visible.split())


def _append(
    level: StockLevel,
    kind: Kind,
    signed_quantity: int,
    details: Details,
    *,
    transfer_id: uuid.UUID | None = None,
    order_line: PurchaseOrderLine | None = None,
) -> StockMovement:
    """Add one line for a level that is already locked."""
    balance = level.quantity + signed_quantity
    if balance < 0:
        REFUSED_MOVEMENTS.labels(kind).inc()
        raise InsufficientStockError(level.quantity, -signed_quantity)
    movement = StockMovement.objects.create(
        product_id=level.product_id,
        warehouse_id=level.warehouse_id,
        kind=kind,
        quantity=signed_quantity,
        balance_after=balance,
        occurred_at=details.occurred_at or timezone.now(),
        recorded_by=details.user,
        reason=_printable(details.reason),
        reference=_printable(details.reference),
        transfer_id=transfer_id,
        order_line=order_line,
    )
    level.quantity = balance
    level.save(update_fields=["quantity", "updated_at"])
    MOVEMENTS.labels(kind).inc()
    return movement


def _earlier_result(key: str, digest: str) -> list[StockMovement] | None:
    """Movements of an earlier request with this key, or None if there was none."""
    kept = LedgerRequest.objects.filter(key=key).first()
    if kept is None:
        return None
    if kept.digest != digest:
        raise RepeatedKeyError
    movements = StockMovement.objects.in_bulk(kept.movement_ids)
    return [movements[pk] for pk in kept.movement_ids]


def once(
    key: str | None, what: Sequence[object], action: Callable[[], list[StockMovement]]
) -> list[StockMovement]:
    """Run `action` in a transaction, a single time per key. A repetition gets the first result.

    The key is stored even when nothing had to change, and it is inserted before the action, so two
    copies that arrive together are served one after the other.
    """
    if not key:
        with transaction.atomic():
            return action()
    digest = hashlib.sha256(json.dumps([str(part) for part in what]).encode()).hexdigest()
    if (earlier := _earlier_result(key, digest)) is not None:
        return earlier
    try:
        with transaction.atomic():
            kept = LedgerRequest.objects.create(key=key, digest=digest)
            movements = action()
            kept.movement_ids = [movement.pk for movement in movements]
            kept.save(update_fields=["movement_ids"])
            return movements
    except IntegrityError:
        # The other copy was first.
        if (earlier := _earlier_result(key, digest)) is not None:
            return earlier
        raise


def record(
    product: Product,
    warehouse: Warehouse,
    kind: Kind,
    quantity: int,
    details: Details,
    *,
    order_line: PurchaseOrderLine | None = None,
) -> StockMovement:
    """Record a receipt, sale, internal use or customer return of `quantity` pieces."""
    if kind not in {Kind.RECEIPT, Kind.SALE, Kind.ISSUE, Kind.RETURN}:
        raise ValidationError("Use transfer() or count() for this kind of movement.")
    _check_quantity(quantity)
    _check_time(details.occurred_at)
    signed = quantity if kind in StockMovement.INBOUND else -quantity

    def add() -> list[StockMovement]:
        level = _lock(product.pk, [warehouse.pk])[warehouse.pk]
        return [_append(level, kind, signed, details, order_line=order_line)]

    what = (kind, product.pk, warehouse.pk, quantity, details.reason, details.reference)
    return once(details.request_key, what, add)[0]


def transfer(
    product: Product, source: Warehouse, target: Warehouse, quantity: int, details: Details
) -> tuple[StockMovement, StockMovement]:
    """Move pieces between two warehouses: both lines are recorded, or none."""
    if source.pk == target.pk:
        raise ValidationError("Choose two different warehouses.")
    _check_quantity(quantity)
    _check_time(details.occurred_at)

    def add() -> list[StockMovement]:
        levels = _lock(product.pk, [source.pk, target.pk])
        transfer_id = uuid.uuid4()
        out = _append(
            levels[source.pk], Kind.TRANSFER_OUT, -quantity, details, transfer_id=transfer_id
        )
        arrival = replace(details, occurred_at=out.occurred_at)
        into = _append(
            levels[target.pk], Kind.TRANSFER_IN, quantity, arrival, transfer_id=transfer_id
        )
        return [out, into]

    places = (source.pk, target.pk)
    what = ("transfer", product.pk, places, quantity, details.reason, details.reference)
    out, into = once(details.request_key, what, add)
    return out, into


def count(
    product: Product, warehouse: Warehouse, counted: int, details: Details
) -> StockMovement | None:
    """Correct the stock after a physical count. Returns None when the count matches."""
    if not 0 <= counted <= MAX_QUANTITY:
        raise ValidationError(f"Enter a quantity between 0 and {MAX_QUANTITY:,}.")
    if not details.reason.strip():
        raise ValidationError("Give the reason of the correction.")

    def add() -> list[StockMovement]:
        level = _lock(product.pk, [warehouse.pk])[warehouse.pk]
        change = counted - level.quantity
        return [_append(level, Kind.ADJUSTMENT, change, details)] if change else []

    what = ("count", product.pk, warehouse.pk, counted, details.reason, details.reference)
    return next(iter(once(details.request_key, what, add)), None)


def stock_card(product: Product, warehouse: Warehouse | None = None) -> QuerySet[StockMovement]:
    """Movements of a product, newest first, each with the running total `running`."""
    movements = StockMovement.objects.filter(product=product)
    if warehouse:
        movements = movements.filter(warehouse=warehouse)
    return (
        movements.select_related("warehouse", "recorded_by", "order_line")
        .annotate(running=Window(Sum("quantity"), order_by=[F("occurred_at").asc(), F("pk").asc()]))
        .order_by("-occurred_at", "-pk")
    )


def verify_ledger() -> list[LedgerMismatch]:
    """Compare every stock level with the sum of its movements."""
    ledger = {
        (row["product_id"], row["warehouse_id"]): row["total"]
        for row in StockMovement.objects.order_by()
        .values("product_id", "warehouse_id")
        .annotate(total=Coalesce(Sum("quantity"), 0))
    }
    levels = {
        (level.product_id, level.warehouse_id): level.quantity
        for level in StockLevel.objects.order_by()
    }
    return [
        LedgerMismatch(
            product, site, levels.get((product, site), 0), ledger.get((product, site), 0)
        )
        for product, site in sorted(ledger.keys() | levels.keys())
        if levels.get((product, site), 0) != ledger.get((product, site), 0)
    ]
