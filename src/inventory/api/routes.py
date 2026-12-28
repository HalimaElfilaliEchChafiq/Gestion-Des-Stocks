"""Routes of the REST API.

A token stands for its owner: the same roles, the same warehouses and the same services as the
screens. Cookies are not accepted, so a page of another site cannot use the API in secret.
"""

import hashlib
from collections.abc import Callable
from datetime import timedelta
from typing import Annotated, Any

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Prefetch, Q, QuerySet
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404
from ninja import Header, NinjaAPI, Query, Status
from ninja.errors import ValidationError as SchemaError
from ninja.pagination import LimitOffsetPagination, paginate
from ninja.security import HttpBearer
from ninja.throttling import AuthRateThrottle

from inventory.api import schemas as s
from inventory.models import (
    ApiToken,
    Category,
    DemandForecast,
    ForecastRun,
    Product,
    PurchaseOrder,
    StockLevel,
    StockMovement,
    Supplier,
    Warehouse,
)
from inventory.services import analysis, purchasing, stock
from inventory.services.permissions import Access, Action
from inventory.web.account import owner_of

CONFLICT = 409
CREATED = 201


class TokenAuth(HttpBearer):
    """`Authorization: Bearer sp_...`, created on the account page."""

    def authenticate(self, request: HttpRequest, token: str) -> ApiToken | None:
        """Find the owner and use their rights."""
        found = owner_of(request, token)
        if found is None:
            return None
        request.user = found.user
        request.access = Access(found.user)  # type: ignore[attr-defined]
        request.access.require(Action.VIEW)  # type: ignore[attr-defined]
        return found


class ApiRequest(HttpRequest):
    """Request with the rights of the owner of the token."""

    auth: ApiToken
    access: Access


api = NinjaAPI(
    title="StockPilot API",
    version="1.0.0",
    description="Stock, movements, forecasts and purchase orders. Create a token on your account "
    "page and send it as `Authorization: Bearer <token>`.",
    auth=TokenAuth(),
    throttle=[AuthRateThrottle(settings.API_RATE)],
    docs_decorator=login_required,
)

ERRORS = {400: s.Problem, 401: s.Problem, 403: s.Problem, 404: s.Problem, 409: s.Problem}


@api.exception_handler(ValidationError)
def _refused(request: HttpRequest, error: ValidationError) -> HttpResponse:
    status = CONFLICT if isinstance(error, stock.InsufficientStockError) else 400
    return api.create_response(request, {"detail": " ".join(error.messages)}, status=status)


@api.exception_handler(PermissionDenied)
def _forbidden(request: HttpRequest, error: PermissionDenied) -> HttpResponse:
    return api.create_response(request, {"detail": str(error)}, status=403)


@api.exception_handler(Http404)
def _missing(request: HttpRequest, error: Http404) -> HttpResponse:
    return api.create_response(request, {"detail": "Not found."}, status=404)


@api.exception_handler(SchemaError)
def _unreadable(request: HttpRequest, error: SchemaError) -> HttpResponse:
    problems = [
        f"{'.'.join(str(part) for part in item['loc'][2:]) or 'body'}: {item['msg']}"
        for item in error.errors
    ]
    return api.create_response(request, {"detail": "; ".join(problems)}, status=422)


def _by[M: (Warehouse, Supplier)](model: type[M], code: str) -> M:
    found = model.objects.filter(code__iexact=code).first()
    if found is None:
        raise ValidationError(f"There is no {model.__name__.lower()} with the code {code!r}.")
    return found


def _product(sku: str) -> Product:
    found = Product.objects.filter(sku__iexact=sku).select_related("supplier").first()
    if found is None:
        raise ValidationError(f"There is no product with the SKU {sku!r}.")
    return found


def _products() -> QuerySet[Product]:
    levels = Prefetch("levels", StockLevel.objects.select_related("warehouse"))
    return Product.objects.select_related("category", "supplier").prefetch_related(levels)


def _orders() -> QuerySet[PurchaseOrder]:
    return PurchaseOrder.objects.select_related("supplier", "warehouse").prefetch_related(
        "lines__product"
    )


# Catalogue -----------------------------------------------------------------------------------


@api.get("/warehouses", response=list[s.WarehouseOut], tags=["Catalogue"])
def warehouses(request: ApiRequest) -> Any:
    """Warehouses in use."""
    return Warehouse.objects.filter(is_active=True)


@api.get("/suppliers", response=list[s.SupplierOut], tags=["Catalogue"])
def suppliers(request: ApiRequest) -> Any:
    """All suppliers."""
    return Supplier.objects.all()


@api.get("/categories", response=list[s.CategoryOut], tags=["Catalogue"])
def categories(request: ApiRequest) -> Any:
    """All categories."""
    return Category.objects.all()


@api.get("/products", response=list[s.ProductOut], tags=["Catalogue"])
@paginate(LimitOffsetPagination, page_size=50)
def products(
    request: ApiRequest,
    search: Annotated[str, Query(description="Part of the name, SKU or barcode")] = "",
    supplier: Annotated[str, Query(description="Supplier code")] = "",
) -> Any:
    """Active products with their stock."""
    found = _products().filter(is_active=True)
    if search:
        found = found.filter(
            Q(name__icontains=search) | Q(sku__icontains=search) | Q(barcode__startswith=search)
        )
    if supplier:
        found = found.filter(supplier__code__iexact=supplier)
    return found


@api.get("/products/{sku}", response={200: s.ProductOut} | ERRORS, tags=["Catalogue"])
def product(request: ApiRequest, sku: str) -> Any:
    """One product."""
    return get_object_or_404(_products(), sku__iexact=sku)


# Ledger --------------------------------------------------------------------------------------


@api.get("/movements", response=list[s.MovementOut], tags=["Stock ledger"])
@paginate(LimitOffsetPagination, page_size=50)
def movements(
    request: ApiRequest, sku: str = "", warehouse: str = "", kind: str = ""
) -> QuerySet[StockMovement]:
    """The ledger, newest first."""
    found = StockMovement.objects.select_related("product", "warehouse", "recorded_by")
    filters = {"product__sku__iexact": sku, "warehouse__code__iexact": warehouse, "kind": kind}
    return found.filter(**{name: value for name, value in filters.items() if value})


def _same(movement: StockMovement, body: s.MovementIn) -> bool:
    return (
        movement.product.sku.casefold() == body.sku.casefold()
        and movement.warehouse.code.casefold() == body.warehouse.casefold()
        and (body.kind == "count" or abs(movement.quantity) == body.quantity)
    )


@api.post(
    "/movements",
    response={CREATED: list[s.MovementOut], 422: s.Problem} | ERRORS,
    tags=["Stock ledger"],
)
def record_movement(
    request: ApiRequest,
    body: s.MovementIn,
    idempotency_key: Annotated[
        str, Header(max_length=200, description="Repeating a request with this key records it once")
    ] = "",
) -> Any:
    """Record a movement. Returns one line, two for a transfer, none when a count matches."""
    request.access.require(Action.MOVE_STOCK)
    found, site = _product(body.sku), _by(Warehouse, body.warehouse)
    request.access.require_warehouses([site.pk])
    user = request.auth.user
    # The key belongs to the person, so nobody can probe the keys of somebody else.
    key = hashlib.sha256(f"{user.pk}:{idempotency_key}".encode()).hexdigest()
    details = stock.Details(
        user,
        reason=body.reason,
        reference=body.reference,
        request_key=key if idempotency_key else None,
    )
    lines: tuple[StockMovement | None, ...]
    if body.kind == "count":
        request.access.require(Action.ADJUST_STOCK)
        lines = (stock.count(found, site, body.quantity, details),)
    elif body.kind == "transfer":
        target = _by(Warehouse, body.to_warehouse)
        request.access.require_warehouses([target.pk])
        lines = stock.transfer(found, site, target, body.quantity, details)
    else:
        lines = (stock.record(found, site, stock.Kind(body.kind), body.quantity, details),)
    if lines[0] and not _same(lines[0], body):
        problem = {"detail": "This Idempotency-Key was used for another movement."}
        return Status(CONFLICT, problem)
    return Status(CREATED, [line for line in lines if line])


# Planning ------------------------------------------------------------------------------------


@api.get("/replenishment", response=list[s.AdviceOut], tags=["Planning"])
def replenishment(
    request: ApiRequest, warehouse: str = "", supplier: str = "", *, due_only: bool = True
) -> Any:
    """Reorder advice, most urgent first."""
    site = _by(Warehouse, warehouse) if warehouse else None
    return [
        s.AdviceOut(
            sku=row.product.sku,
            name=row.product.name,
            supplier=row.product.supplier.code,
            warehouse=row.warehouse.code,
            urgency=row.advice.urgency,
            on_hand=row.on_hand,
            on_order=row.on_order,
            expected_per_day=round(row.advice.daily_demand, 2),
            reorder_point=row.advice.reorder_point,
            safety_stock=row.advice.safety_stock,
            stockout_on=row.advice.stockout_on,
            suggested_quantity=row.advice.suggested_quantity,
            cost=row.value,
        )
        for row in analysis.replenishment(warehouse=site)
        if (row.advice.needs_order or not due_only)
        and supplier.casefold() in {"", row.product.supplier.code.casefold()}
    ]


@api.get(
    "/products/{sku}/forecast", response={200: list[s.ForecastOut]} | ERRORS, tags=["Planning"]
)
def forecast(request: ApiRequest, sku: str) -> Any:
    """Expected demand of one product, one entry per warehouse."""
    found = get_object_or_404(Product, sku__iexact=sku)
    rows = DemandForecast.objects.filter(
        product=found, run__status=ForecastRun.Status.DONE
    ).select_related("run", "warehouse")
    return [
        s.ForecastOut(
            sku=found.sku,
            warehouse=row.warehouse.code,
            first_day=row.run.history_until + timedelta(days=1),
            expected=row.mean,
            low=row.low,
            high=row.high,
        )
        for row in rows
    ]


# Purchase orders -----------------------------------------------------------------------------


@api.get("/orders", response=list[s.OrderOut], tags=["Purchase orders"])
@paginate(LimitOffsetPagination, page_size=50)
def orders(request: ApiRequest, status: str = "", supplier: str = "") -> Any:
    """Purchase orders, newest first."""
    filters = {"status": status, "supplier__code__iexact": supplier}
    return _orders().filter(**{name: value for name, value in filters.items() if value})


@api.get("/orders/{number}", response={200: s.OrderOut} | ERRORS, tags=["Purchase orders"])
def order(request: ApiRequest, number: str) -> Any:
    """One purchase order."""
    return get_object_or_404(_orders(), number__iexact=number)


@api.post(
    "/orders",
    response={CREATED: s.OrderOut, 422: s.Problem} | ERRORS,
    tags=["Purchase orders"],
)
def create_order(request: ApiRequest, body: s.OrderIn) -> Any:
    """Create a draft."""
    request.access.require(Action.MANAGE_ORDERS)
    quantities: dict[Product, int] = {}
    for line in body.lines:
        found = _product(line.sku)
        quantities[found] = quantities.get(found, 0) + line.quantity
    created = purchasing.create_order(
        _by(Supplier, body.supplier), _by(Warehouse, body.warehouse), quantities, request.auth.user
    )
    return Status(CREATED, _orders().get(pk=created.pk))


def _change(
    number: str, action: Callable[[PurchaseOrder], object], request: ApiRequest
) -> PurchaseOrder:
    request.access.require(Action.MANAGE_ORDERS)
    action(get_object_or_404(PurchaseOrder, number__iexact=number))
    return _orders().get(number__iexact=number)


@api.post("/orders/{number}/send", response={200: s.OrderOut} | ERRORS, tags=["Purchase orders"])
def send_order(request: ApiRequest, number: str) -> Any:
    """Mark a draft as sent."""
    return _change(number, lambda o: purchasing.send_order(o, request.auth.user), request)


@api.post("/orders/{number}/cancel", response={200: s.OrderOut} | ERRORS, tags=["Purchase orders"])
def cancel_order(request: ApiRequest, number: str) -> Any:
    """Cancel a draft or the open remainder of an order."""
    return _change(number, lambda o: purchasing.cancel_order(o, request.auth.user), request)


@api.post(
    "/orders/{number}/receive",
    response={200: s.OrderOut, 422: s.Problem} | ERRORS,
    tags=["Purchase orders"],
)
def receive_order(request: ApiRequest, number: str, body: s.DeliveryIn) -> Any:
    """Record a delivery. Pieces that did not arrive stay open."""
    request.access.require(Action.MOVE_STOCK)
    found = get_object_or_404(_orders(), number__iexact=number)
    request.access.require_warehouses([found.warehouse_id])
    lines = {line.product.sku.casefold(): line.pk for line in found.lines.all()}
    quantities: dict[int, int] = {}
    for line in body.lines:
        pk = lines.get(line.sku.casefold())
        if pk is None:
            raise ValidationError(f"{line.sku} is not part of {found.number}.")
        quantities[pk] = quantities.get(pk, 0) + line.quantity
    purchasing.receive_lines(found, quantities, request.auth.user)
    return _orders().get(pk=found.pk)
