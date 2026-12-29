"""Movements: the ledger, the movement dialog and the scan screen."""

from datetime import timedelta
from typing import Any

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db.models import Q, QuerySet
from django.http import HttpRequest, HttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from inventory.models import Product, StockLevel, StockMovement, Warehouse
from inventory.services import exporting, stock
from inventory.services.permissions import Action
from inventory.web.common import (
    PAGE_SIZES,
    UNPROCESSABLE,
    AppRequest,
    active_warehouses,
    as_date,
    as_id,
    chosen_warehouse,
    dialog,
    is_partial,
    messages_of,
    page,
    paginate,
    toast,
)
from inventory.web.forms import COUNT, TRANSFER, MovementForm
from inventory.web.products import as_file

EXPORT_LIMIT = 100_000


def filtered(request: HttpRequest) -> QuerySet[StockMovement]:
    """Movements that match the filters of the address."""
    params = request.GET
    movements = StockMovement.objects.select_related("product", "warehouse", "recorded_by")
    if params.get("kind") == TRANSFER:
        movements = movements.filter(kind__startswith=TRANSFER)
    elif params.get("kind") in StockMovement.Kind.values:
        movements = movements.filter(kind=params["kind"])
    if params.get("warehouse"):
        movements = movements.filter(warehouse__code=params["warehouse"])
    if (person := as_id(params.get("person", ""))) is not None:
        movements = movements.filter(recorded_by_id=person)
    if text := params.get("q", "").strip():
        movements = movements.filter(
            Q(product__sku__icontains=text)
            | Q(product__name__icontains=text)
            | Q(reference__icontains=text)
        )
    if first := as_date(params.get("from", "")):
        movements = movements.filter(occurred_at__date__gte=first)
    if last := as_date(params.get("to", "")):
        movements = movements.filter(occurred_at__date__lte=last)
    return movements


@page()
def movement_list(request: AppRequest) -> HttpResponse:
    """The whole ledger, newest first."""
    context: dict[str, Any] = {
        "results": paginate(request, filtered(request), PAGE_SIZES[1]),
        "sizes": PAGE_SIZES,
    }
    if is_partial(request):
        return render(request, "stock/_movements.html", context)
    context |= {
        "warehouses": active_warehouses(),
        "people": User.objects.filter(movements__isnull=False).distinct().order_by("first_name"),
        "kinds": [
            (StockMovement.Kind.RECEIPT, "Receipts"),
            (StockMovement.Kind.SALE, "Sales"),
            (StockMovement.Kind.ISSUE, "Internal use"),
            (TRANSFER, "Transfers"),
            (StockMovement.Kind.ADJUSTMENT, "Adjustments"),
            (StockMovement.Kind.RETURN, "Customer returns"),
        ],
    }
    return render(request, "stock/movements.html", context)


@page()
def export(request: AppRequest) -> HttpResponseBase:
    """The filtered ledger as CSV or Excel: the last year unless dates are given."""
    movements = filtered(request)
    if not request.GET.get("from"):
        movements = movements.filter(occurred_at__gte=timezone.now() - timedelta(days=365))
    rows = exporting.movement_rows(movements[:EXPORT_LIMIT].iterator(chunk_size=2000))
    return as_file(request.GET.get("format"), "movements", exporting.MOVEMENT_COLUMNS, rows)


def _apply(request: AppRequest, product: Product, form: MovementForm) -> str:
    """Record the movement and describe it."""
    data = form.cleaned_data
    source: Warehouse = data["warehouse"]
    details = stock.Details(
        request.user,
        reason=data["reason"],
        reference=data["reference"],
        request_key=data["request_key"],
    )
    quantity: int = data["quantity"]
    if data["kind"] == COUNT:
        request.access.require(Action.ADJUST_STOCK)
        movement = stock.count(product, source, quantity, details)
        if movement is None:
            return f"The count matches: {quantity:,} in {source.name}."
        return f"Corrected by {movement.quantity:+,}. {movement.balance_after:,} in {source.name}."
    if data["kind"] == TRANSFER:
        target: Warehouse | None = data["target"]
        if target is None:
            raise ValidationError("Choose the warehouse that receives the pieces.")
        out, _ = stock.transfer(product, source, target, quantity, details)
        return f"{quantity:,} moved to {target.name}. {out.balance_after:,} left in {source.name}."
    movement = stock.record(product, source, stock.Kind(data["kind"]), quantity, details)
    verb = {"receipt": "received", "sale": "sold", "issue": "used", "return": "returned"}
    return (
        f"{quantity:,} {verb[data['kind']]}. {movement.balance_after:,} left in {source.name}."
        if movement.quantity < 0
        else f"{quantity:,} {verb[data['kind']]}. {movement.balance_after:,} in {source.name}."
    )


@page(Action.MOVE_STOCK)
def move(request: AppRequest, pk: int) -> HttpResponse:
    """Dialog that records one movement."""
    product = get_object_or_404(Product, pk=pk)
    initial = {
        "kind": request.GET.get("kind", "receipt"),
        "warehouse": chosen_warehouse(request.GET, active_warehouses()),
    }
    form = MovementForm(request.access, request.POST or None, initial=initial)
    levels = StockLevel.objects.filter(product=product, warehouse__in=request.access.warehouse_ids)
    context = {
        "form": form,
        "product": product,
        "levels": {level.warehouse_id: level.quantity for level in levels},
    }
    if request.method != "POST":
        return dialog(request, "stock/_move.html", context)
    if not form.is_valid():
        return dialog(request, "stock/_move.html", context, invalid=True)
    try:
        text = _apply(request, product, form)
    except ValidationError as error:
        form.add_error(None, error)
        return dialog(request, "stock/_move.html", context, invalid=True)
    return toast(HttpResponse(status=204), text, "stock-changed", "close-dialog")


# Scan screen ---------------------------------------------------------------------------------


def _scanned(request: AppRequest, product: Product) -> dict[str, Any]:
    """Product found by its code, with the buttons for one warehouse."""
    allowed = [w for w in active_warehouses() if request.access.can_move_in(w.pk)]
    warehouse = chosen_warehouse(request.POST or request.GET, allowed) or next(iter(allowed), None)
    levels = {level.warehouse_id: level.quantity for level in product.levels.all()}
    return {
        "product": product,
        "warehouses": allowed,
        "warehouse": warehouse,
        "on_hand": levels.get(warehouse.pk, 0) if warehouse else 0,
        "elsewhere": [
            (w, levels.get(w.pk, 0))
            for w in active_warehouses()
            if warehouse and w.pk != warehouse.pk
        ],
        "form": MovementForm(request.access),
        "kind": request.POST.get("kind") or request.GET.get("kind") or "receipt",
        "recent": product.movements.filter(warehouse=warehouse).select_related("recorded_by")[:4],
    }


def _panel(
    request: AppRequest, product: Product, *, done: str = "", problem: str = ""
) -> HttpResponse:
    context = _scanned(request, product) | {"done": done, "problem": problem}
    status = UNPROCESSABLE if problem else 200
    return render(request, "stock/_scanned.html", context, status=status)


def _by_code(code: str) -> Product | None:
    code = code.strip()
    if not code:
        return None
    active = Product.objects.filter(is_active=True)
    # The number under the bars wins over a SKU that looks the same.
    return active.filter(barcode=code).first() or active.filter(sku__iexact=code).first()


@page(Action.MOVE_STOCK)
def scan(request: AppRequest) -> HttpResponse:
    """Camera or keyboard, then one confirmation."""
    code = request.GET.get("code", "")
    product = _by_code(code)
    context: dict[str, Any] = {
        "code": code,
        "missing": bool(code) and product is None,
        "mine": StockMovement.objects.filter(
            recorded_by=request.user, occurred_at__date=timezone.localdate()
        ).select_related("product", "warehouse")[:8],
    }
    if product:
        context |= _scanned(request, product)
    return render(request, "stock/scan.html", context)


@page(Action.MOVE_STOCK)
def scan_find(request: AppRequest) -> HttpResponse:
    """Product behind a scanned code."""
    code = request.GET.get("code", "")
    if product := _by_code(code):
        return _panel(request, product)
    return render(request, "stock/_not_found.html", {"code": code})


@page(Action.MOVE_STOCK)
def scan_move(request: AppRequest, pk: int) -> HttpResponse:
    """Record the movement of the scan screen and show the new quantity."""
    product = get_object_or_404(Product, pk=pk)
    data = request.POST.copy()
    warehouse = chosen_warehouse(request.POST, active_warehouses())
    if warehouse:
        request.access.require_warehouses([warehouse.pk])
        data["warehouse"] = str(warehouse.pk)
    form = MovementForm(request.access, data)
    if not form.is_valid():
        problem = "Enter a whole number of pieces." if "quantity" in form.errors else ""
        problem = problem or "Choose what to do and where."
        return _panel(request, product, problem=problem)
    try:
        text = _apply(request, product, form)
    except ValidationError as error:
        return _panel(request, product, problem=messages_of(error))
    return _panel(request, product, done=text)
