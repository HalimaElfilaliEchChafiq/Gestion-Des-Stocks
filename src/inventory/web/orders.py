"""Replenishment board and purchase orders."""

import uuid
from collections import defaultdict
from decimal import Decimal
from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from inventory.models import Product, PurchaseOrder, StockMovement, Supplier, Warehouse
from inventory.services import analysis, planning, purchasing
from inventory.services.permissions import Action
from inventory.web.common import (
    AppRequest,
    active_warehouses,
    as_id,
    chosen_warehouse,
    is_partial,
    messages_of,
    page,
    paginate,
)

SERVICE_LEVELS = (90, 95, 98)
Status = PurchaseOrder.Status


def _number(text: str) -> int:
    """Whole number typed by a person, or -1."""
    return int(text) if text.strip().isdecimal() else -1


def _create_orders(request: AppRequest) -> HttpResponse:
    """One draft per supplier and warehouse from the ticked lines."""
    lines: dict[tuple[int, int], dict[int, int]] = defaultdict(dict)
    picks = [pick.split(":") for pick in request.POST.getlist("pick")]
    pairs = [
        (product_id, warehouse_id)
        for p, w in (x for x in picks if len(x) == 2)  # noqa: PLR2004
        if (product_id := as_id(p)) and (warehouse_id := as_id(w))
    ]
    products = Product.objects.select_related("supplier").in_bulk([p for p, _ in pairs])
    warehouses = Warehouse.objects.in_bulk([w for _, w in pairs])
    try:
        for product_id, warehouse_id in pairs:
            product = products.get(product_id)
            if product is None or warehouse_id not in warehouses:
                raise ValidationError("A selected product no longer exists. Reload the page.")
            quantity = _number(request.POST.get(f"qty-{product_id}-{warehouse_id}", ""))
            if quantity < 1:
                raise ValidationError(f"Enter a quantity of at least 1 for {product}.")
            lines[product.supplier_id, warehouse_id][product_id] = quantity
        if not lines:
            raise ValidationError("Tick at least one product.")
        with transaction.atomic():
            suppliers = Supplier.objects.in_bulk({supplier for supplier, _ in lines})
            created = [
                purchasing.create_order(
                    suppliers[supplier],
                    warehouses[warehouse],
                    {products[pk]: quantity for pk, quantity in quantities.items()},
                    request.user,
                )
                for (supplier, warehouse), quantities in lines.items()
            ]
    except ValidationError as error:
        messages.error(request, messages_of(error))
        return redirect("replenishment")
    if len(created) == 1:
        messages.success(request, f"Draft {created[0].number} created. Check it, then send it.")
        return redirect(created[0])
    messages.success(request, f"{len(created)} drafts created, one per supplier and warehouse.")
    return redirect("order_list")


@page()
def board(request: AppRequest) -> HttpResponse:
    """What to order today, grouped by supplier and warehouse."""
    if request.method == "POST":
        request.access.require(Action.MANAGE_ORDERS)
        return _create_orders(request)
    warehouses = active_warehouses()
    warehouse = chosen_warehouse(request.GET, warehouses)
    level = request.GET.get("service", "")
    fixed = int(level) / 100 if level.isdecimal() and int(level) in SERVICE_LEVELS else None
    everything = request.GET.get("show") == "soon"
    rows = [
        row
        for row in analysis.replenishment(
            warehouse=warehouse, policy=planning.Policy(service_level=fixed)
        )
        if row.advice.needs_order or (everything and row.advice.urgency == planning.Urgency.SOON)
    ]
    grouped: dict[tuple[str, str], list[analysis.ReplenishmentRow]] = defaultdict(list)
    for row in rows:
        grouped[row.product.supplier.name, row.warehouse.name].append(row)
    groups: list[dict[str, Any]] = [
        {
            "supplier": lines[0].product.supplier,
            "warehouse": lines[0].warehouse,
            "rows": lines,
            "total": sum((line.value for line in lines), Decimal(0)),
        }
        for _, lines in sorted(grouped.items())
    ]
    context = {
        "groups": groups,
        "suppliers": len({supplier for supplier, _ in grouped}),
        "count": len(rows),
        "total": sum((row.value for row in rows), Decimal(0)),
        "warehouses": warehouses,
        "warehouse": warehouse,
        "service": level if fixed else "",
        "levels": SERVICE_LEVELS,
        "everything": everything,
        "run": analysis.latest_run(),
        "policy": planning.Policy(),
    }
    return render(request, "orders/board.html", context)


@page()
def order_list(request: AppRequest) -> HttpResponse:
    """Purchase orders by status."""
    status = request.GET.get("status", "open")
    today = timezone.localdate()
    orders = PurchaseOrder.objects.select_related("supplier", "warehouse", "created_by")
    late = Q(status__in=PurchaseOrder.OPEN, expected_on__lt=today)
    counts = PurchaseOrder.objects.aggregate(
        open=Count("pk", filter=Q(status__in=PurchaseOrder.OPEN)),
        late=Count("pk", filter=late),
        draft=Count("pk", filter=Q(status=Status.DRAFT)),
        received=Count("pk", filter=Q(status=Status.RECEIVED)),
        cancelled=Count("pk", filter=Q(status=Status.CANCELLED)),
    )
    if status not in counts:
        status = "open"
    if status == "open":
        orders = orders.filter(status__in=PurchaseOrder.OPEN).order_by("expected_on", "pk")
    elif status == "late":
        orders = orders.filter(late).order_by("expected_on", "pk")
    else:
        orders = orders.filter(status=status)
    if text := request.GET.get("q", "").strip():
        orders = orders.filter(Q(number__icontains=text) | Q(supplier__name__icontains=text))
    results = paginate(request, orders.prefetch_related("lines"))
    context = {
        "results": results,
        "rows": [
            {
                "order": order,
                "late": order.is_late(today),
                "ordered": sum(line.quantity_ordered for line in order.lines.all()),
                "arrived": sum(line.quantity_received for line in order.lines.all()),
            }
            for order in results
        ],
        "status": status,
        "tabs": [(name, name.title(), number) for name, number in counts.items()],
    }
    template = "orders/_table.html" if is_partial(request) else "orders/list.html"
    return render(request, template, context)


@page()
def detail(request: AppRequest, pk: int) -> HttpResponse:
    """One order: lines, deliveries, next step."""
    order = get_object_or_404(
        PurchaseOrder.objects.select_related("supplier", "warehouse", "created_by"), pk=pk
    )
    lines = list(order.lines.select_related("product"))
    ordered = sum(line.quantity_ordered for line in lines)
    arrived = sum(line.quantity_received for line in lines)
    context = {
        "order": order,
        "lines": lines,
        "total": sum((line.amount for line in lines), Decimal(0)),
        "ordered": ordered,
        "arrived": arrived,
        "still_open": sum(line.quantity_open for line in lines),
        "progress": round(100 * arrived / ordered) if ordered else 0,
        "late": order.is_late(timezone.localdate()),
        "receipts": StockMovement.objects.filter(order_line__order=order).select_related(
            "product", "recorded_by"
        ),
        "may_receive": request.access.can_move_in(order.warehouse_id) and order.is_open,
        "may_edit": request.access.manages_orders and order.status == Status.DRAFT,
        "receiving": request.GET.get("receive") == "1",
        "request_key": uuid.uuid4().hex,
    }
    return render(request, "orders/detail.html", context)


def _save_lines(request: AppRequest, order: PurchaseOrder) -> str:
    with transaction.atomic():
        for line in order.lines.select_related("product"):
            text = request.POST.get(f"line-{line.pk}")
            if text is not None and _number(text) != line.quantity_ordered:
                purchasing.set_quantity(line, _number(text), request.user)
    return "Quantities saved."


def _receive(request: AppRequest, order: PurchaseOrder) -> str:
    quantities = {
        pk: _number(str(value) or "0")
        for name, value in request.POST.items()
        if name.startswith("line-") and (pk := as_id(name.removeprefix("line-")))
    }
    if any(quantity < 0 for quantity in quantities.values()):
        raise ValidationError("Enter whole numbers.")
    recorded = purchasing.receive_lines(
        order, quantities, request.user, request_key=request.POST.get("request_key", "")[:64]
    )
    pieces = sum(movement.quantity for movement in recorded)
    order.refresh_from_db()
    rest = " The rest stays open." if order.is_open else " The order is complete."
    return f"{pieces:,} pieces received.{rest}"


@page()
def step(request: AppRequest, pk: int, step: str) -> HttpResponse:
    """Save, send, receive or cancel."""
    order = get_object_or_404(PurchaseOrder, pk=pk)
    if request.method != "POST":
        return redirect(order)
    try:
        if step == "receive":
            request.access.require_warehouses([order.warehouse_id])
            text = _receive(request, order)
        else:
            request.access.require(Action.MANAGE_ORDERS)
            if step == "save":
                text = _save_lines(request, order)
            elif step == "send":
                _save_lines(request, order)
                sent = purchasing.send_order(order, request.user)
                text = f"{sent.number} sent. Delivery expected on {sent.expected_on:%d %B}."
            elif step == "cancel":
                purchasing.cancel_order(order, request.user)
                text = f"{order.number} cancelled."
            else:
                raise Http404
    except ValidationError as error:
        messages.error(request, messages_of(error))
    else:
        messages.success(request, text)
    return redirect(order)
