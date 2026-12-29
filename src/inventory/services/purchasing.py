"""Purchase orders: create, change, send, receive, cancel."""

import uuid
from collections.abc import Mapping
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from inventory.models import (
    Product,
    PurchaseOrder,
    PurchaseOrderLine,
    StockMovement,
    Supplier,
    Warehouse,
)
from inventory.services import audit, stock

Status = PurchaseOrder.Status
NUMBER_PREFIX = "PO-"
FIRST_NUMBER = 1000


@transaction.atomic
def create_order(
    supplier: Supplier, warehouse: Warehouse, quantities: Mapping[Product, int], user: User
) -> PurchaseOrder:
    """Create a draft with one line per product."""
    if not quantities:
        raise ValidationError("Select at least one product.")
    if not warehouse.is_active:
        raise ValidationError(f"{warehouse} is closed. Choose another warehouse.")
    for product, quantity in quantities.items():
        if product.supplier_id != supplier.pk:
            raise ValidationError(f"{product} is not supplied by {supplier}.")
        if not 0 < quantity <= stock.MAX_QUANTITY:
            raise ValidationError(f"Enter a quantity of at least 1 for {product}.")
    order = PurchaseOrder.objects.create(
        number=uuid.uuid4().hex[:16], supplier=supplier, warehouse=warehouse, created_by=user
    )
    # The number comes from the primary key, so two orders created together never share one.
    order.number = f"{NUMBER_PREFIX}{FIRST_NUMBER + order.pk:05d}"
    order.save(update_fields=["number"])
    PurchaseOrderLine.objects.bulk_create(
        PurchaseOrderLine(
            order=order, product=product, quantity_ordered=quantity, unit_cost=product.unit_cost
        )
        for product, quantity in quantities.items()
    )
    audit.record(user, "created", order, {"lines": len(quantities)})
    return order


def _locked(order: PurchaseOrder) -> PurchaseOrder:
    return PurchaseOrder.objects.select_for_update().get(pk=order.pk)


@transaction.atomic
def set_quantity(line: PurchaseOrderLine, quantity: int, user: User) -> None:
    """Change a line of a draft. Zero removes the line."""
    order = _locked(line.order)
    if order.status != Status.DRAFT:
        raise ValidationError("Only a draft can be changed.")
    if not 0 <= quantity <= stock.MAX_QUANTITY:
        raise ValidationError(f"Enter a quantity between 0 and {stock.MAX_QUANTITY:,}.")
    before = line.quantity_ordered
    if quantity == 0:
        line.delete()
    else:
        line.quantity_ordered = quantity
        line.save(update_fields=["quantity_ordered"])
    audit.record(user, "changed", order, {str(line.product): [before, quantity]})


@transaction.atomic
def send_order(order: PurchaseOrder, user: User) -> PurchaseOrder:
    """Mark a draft as sent and set the expected delivery date from the longest lead time."""
    order = _locked(order)
    if order.status != Status.DRAFT:
        raise ValidationError("Only a draft can be sent.")
    lines = list(order.lines.select_related("product__supplier"))
    if not lines:
        raise ValidationError("The order has no lines.")
    now = timezone.now()
    order.status = Status.SENT
    order.sent_at = now
    order.expected_on = timezone.localdate(now) + timedelta(
        days=max(line.product.lead_days for line in lines)
    )
    order.save(update_fields=["status", "sent_at", "expected_on"])
    audit.record(user, "sent", order, {"expected_on": str(order.expected_on)})
    return order


def receive_lines(
    order: PurchaseOrder,
    quantities: Mapping[int, int],
    user: User,
    *,
    request_key: str | None = None,
) -> list[StockMovement]:
    """Record a delivery. `quantities` maps line ids to pieces; the rest stays open."""
    what = ("delivery", order.pk, sorted(quantities.items()))
    return stock.once(request_key, what, lambda: _receive_lines(order, quantities, user))


def _receive_lines(
    order: PurchaseOrder, quantities: Mapping[int, int], user: User
) -> list[StockMovement]:
    order = _locked(order)
    if not order.is_open:
        raise ValidationError("Only a sent order can be received.")
    lines = {line.pk: line for line in order.lines.select_related("product")}
    if unknown := quantities.keys() - lines.keys():
        raise ValidationError(f"Unknown order lines: {sorted(unknown)}.")
    movements = []
    # One order for everybody who locks several products: nobody waits for the other in a circle.
    for pk in sorted(quantities, key=lambda pk: lines[pk].product_id):
        quantity, line = quantities[pk], lines[pk]
        if quantity == 0:
            continue
        if not 0 < quantity <= line.quantity_open:
            raise ValidationError(f"{line.product}: at most {line.quantity_open} pieces are open.")
        details = stock.Details(user, reference=order.number)
        movements.append(
            stock.record(
                line.product,
                order.warehouse,
                StockMovement.Kind.RECEIPT,
                quantity,
                details,
                order_line=line,
            )
        )
        line.quantity_received += quantity
        line.save(update_fields=["quantity_received"])
    if not movements:
        raise ValidationError("Enter the received quantity of at least one line.")
    complete = all(line.quantity_open == 0 for line in lines.values())
    order.status = Status.RECEIVED if complete else Status.PARTIAL
    order.closed_at = timezone.now() if complete else None
    order.save(update_fields=["status", "closed_at"])
    audit.record(
        user, "received", order, {"pieces": sum(movement.quantity for movement in movements)}
    )
    return movements


@transaction.atomic
def cancel_order(order: PurchaseOrder, user: User) -> PurchaseOrder:
    """Cancel a draft, or the open remainder of a sent order."""
    order = _locked(order)
    if order.status not in {Status.DRAFT, *PurchaseOrder.OPEN}:
        raise ValidationError("This order is already closed.")
    order.status = Status.CANCELLED
    order.closed_at = timezone.now()
    order.save(update_fields=["status", "closed_at"])
    audit.record(user, "cancelled", order)
    return order


def open_quantities() -> dict[tuple[int, int], int]:
    """Pieces on order and not yet delivered, by (product, warehouse)."""
    rows = (
        PurchaseOrderLine.objects.filter(order__status__in=PurchaseOrder.OPEN)
        .order_by()
        .values("product_id", "order__warehouse_id")
        .annotate(total=Sum(F("quantity_ordered") - F("quantity_received")))
    )
    return {(row["product_id"], row["order__warehouse_id"]): row["total"] for row in rows}
