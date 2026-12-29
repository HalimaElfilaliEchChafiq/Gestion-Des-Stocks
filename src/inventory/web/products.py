"""Product list, product page, forms and labels."""

import io
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import timedelta
from typing import Any

import barcode
import segno
from django.db import transaction
from django.db.models import Exists, OuterRef, Prefetch, Q, QuerySet, Subquery, Sum
from django.db.models.functions import Coalesce
from django.http import FileResponse, Http404, HttpRequest, HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.safestring import SafeString, mark_safe

from inventory.models import (
    Category,
    DemandForecast,
    Product,
    StockLevel,
    StockMovement,
    Supplier,
    Warehouse,
)
from inventory.services import analysis, audit, exporting, forecasting, planning, stock
from inventory.services.permissions import Action
from inventory.web.common import (
    PAGE_SIZES,
    AppRequest,
    active_warehouses,
    as_id,
    chosen_warehouse,
    is_partial,
    page,
    paginate,
)
from inventory.web.forms import ProductForm

SORTS = {
    "name": ("name", "pk"),
    "sku": ("sku",),
    "stock": ("stock_total", "pk"),
    "cost": ("unit_cost", "pk"),
    "price": ("sale_price", "pk"),
    "value": ("classification__yearly_value", "pk"),
}
HISTORY_SHOWN = 70
EXPLAINED = {planning.Urgency.OUT, planning.Urgency.ORDER_NOW, planning.Urgency.SOON}
AUDITED = (
    "sku", "barcode", "name", "category", "supplier", "unit_cost", "sale_price",
    "lead_time_days", "min_order_qty", "pack_size", "is_active", "description", "photo",
)  # fmt: skip
URGENCIES = {
    planning.Urgency.OUT: "Out of stock",
    planning.Urgency.ORDER_NOW: "Order today",
    planning.Urgency.SOON: "Order soon",
    planning.Urgency.HEALTHY: "Healthy",
    planning.Urgency.EXCESS: "Too much stock",
    planning.Urgency.NO_DEMAND: "No demand",
}
MAX_LABELS = 60
EAN_LENGTH = 13
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def filtered(request: HttpRequest) -> QuerySet[Product]:
    """Products that match the filters of the address."""
    params = request.GET
    products = with_total(Product.objects.select_related("category", "supplier", "classification"))
    products = products.filter(is_active=params.get("state") != "inactive")
    for word in params.get("q", "").split()[:6]:
        products = products.filter(
            Q(name__icontains=word) | Q(sku__icontains=word) | Q(barcode__startswith=word)
        )
    for name, path in (("category", "category_id"), ("supplier", "supplier_id")):
        if (chosen := as_id(params.get(name, ""))) is not None:
            products = products.filter(**{path: chosen})
    letters = params.get("class", "").upper()
    if letters[:1] in {"A", "B", "C"}:
        products = products.filter(classification__abc=letters[0])
    if letters[-1:] in {"X", "Y", "Z"}:
        products = products.filter(classification__xyz=letters[-1])
    if params.get("state") in URGENCIES:
        products = products.filter(pk__in=_with_urgency(params["state"]))
    elif params.get("state") == "empty":
        products = products.filter(
            Exists(StockLevel.objects.filter(product=OuterRef("pk"), quantity=0))
        )
    key = params.get("sort", "name")
    fields = SORTS.get(key.removeprefix("-"), SORTS["name"])
    return products.order_by(*(f"-{f}" if key.startswith("-") else f for f in fields))


def _with_urgency(state: str) -> list[int]:
    """Products whose most urgent warehouse is in this state."""
    first: dict[int, planning.Urgency] = {}
    for row in analysis.replenishment():
        first.setdefault(row.product.pk, row.advice.urgency)
    return [pk for pk, urgency in first.items() if urgency == state]


def with_total(products: QuerySet[Product]) -> QuerySet[Product]:
    """Add the stock of all warehouses. A subquery keeps the count of the list cheap."""
    total = (
        StockLevel.objects.filter(product=OuterRef("pk"))
        .order_by()
        .values("product")
        .annotate(total=Sum("quantity"))
        .values("total")
    )
    return products.annotate(stock_total=Coalesce(Subquery(total), 0))


@page()
def product_list(request: AppRequest) -> HttpResponse:
    """Dense table with inline filters."""
    warehouses = active_warehouses()
    # Only the numbers of the products are sorted. The rest is read for the visible rows.
    results = paginate(request, filtered(request).values_list("pk", flat=True))
    weakest: dict[int, analysis.ReplenishmentRow] = {}
    on_order: Counter[int] = Counter()
    ids = list[Any](results)
    found = (
        Product.objects.select_related("category", "supplier", "classification")
        .prefetch_related(Prefetch("levels", StockLevel.objects.order_by()))
        .in_bulk(ids)
    )
    for row in analysis.replenishment(products=ids):
        # The rows are sorted by urgency, so the first one is the one to show.
        weakest.setdefault(row.product.pk, row)
        on_order[row.product.pk] += row.on_order
    rows = []
    for product in (found[pk] for pk in ids):
        levels = {level.warehouse_id: level.quantity for level in product.levels.all()}
        rows.append(
            {
                "product": product,
                "levels": [(w, levels.get(w.pk, 0)) for w in warehouses],
                "total": sum(levels.values()),
                "advice": (weak := weakest.get(product.pk)) and weak.advice,
                "site": weak and weak.warehouse,
                "reason": weak.reason if weak else "",
                "explained": weak is not None and weak.advice.urgency in EXPLAINED,
                "on_order": on_order[product.pk],
            }
        )
    context: dict[str, Any] = {
        "results": results,
        "rows": rows,
        "warehouses": warehouses,
        "sort": request.GET.get("sort", "name"),
        "sizes": PAGE_SIZES,
    }
    if is_partial(request):
        return render(request, "products/_table.html", context)
    context |= {
        "categories": Category.objects.all(),
        "suppliers": Supplier.objects.all(),
        "states": URGENCIES.items(),
        "classes": [a + x for a in "ABC" for x in "XYZ"],
    }
    return render(request, "products/list.html", context)


@page()
def export(request: AppRequest) -> HttpResponse | StreamingHttpResponse:
    """The filtered list as CSV or Excel. The file can be imported again."""
    warehouses = active_warehouses()
    products = filtered(request).prefetch_related("levels")
    rows = exporting.product_rows(products, warehouses, chosen_warehouse(request.GET, warehouses))
    columns = exporting.product_columns(warehouses)
    return as_file(request.GET.get("format"), "products", columns, rows)


def as_file(
    wanted: str | None, name: str, columns: tuple[str, ...], rows: Iterable[Sequence[Any]]
) -> HttpResponse | StreamingHttpResponse:
    """Download in the wanted format."""
    stem = f"{name}-{timezone.localdate():%Y-%m-%d}"
    response: HttpResponse | StreamingHttpResponse
    if wanted == "xlsx":
        response = HttpResponse(exporting.as_xlsx(name.title(), columns, rows), content_type=XLSX)
        response["Content-Disposition"] = f'attachment; filename="{stem}.xlsx"'
        return response
    response = StreamingHttpResponse(
        exporting.as_csv(columns, rows), content_type="text/csv; charset=utf-8"
    )
    response["Content-Disposition"] = f'attachment; filename="{stem}.csv"'
    return response


def _get(pk: int) -> Product:
    return get_object_or_404(
        Product.objects.select_related("category", "supplier", "classification"), pk=pk
    )


def forecast_chart(
    product: Product, row: analysis.ReplenishmentRow | None, warehouse: Warehouse
) -> dict[str, Any] | None:
    """Series for the forecast chart: past demand, forecast, band, expected stock."""
    if row is None:
        return None
    today = timezone.localdate()
    first = today - timedelta(days=HISTORY_SHOWN)
    past = {first + timedelta(days=i): 0 for i in range(HISTORY_SHOWN)}
    change = dict.fromkeys([*past, today], 0)
    movements = StockMovement.objects.filter(
        product=product, warehouse=warehouse, occurred_at__date__gte=first
    ).values_list("occurred_at", "kind", "quantity")
    for at, kind, quantity in movements.order_by():
        moved_on = timezone.localdate(at)
        change[moved_on] += quantity
        if kind in StockMovement.DEMAND and moved_on in past:
            past[moved_on] -= quantity
    # Counted back from the stock of now, so the line always ends at the number on the screen.
    closing, shelf = row.on_hand, []
    for moved_on in reversed(change):
        shelf.append(closing)
        closing -= change[moved_on]
    past_stock = shelf[:0:-1]
    forecast: DemandForecast = row.forecast
    window = analysis.upcoming(forecast, forecast.run.history_until, today)
    mean = forecast.mean[window]
    left, stock_line = float(row.on_hand), []
    for wanted in mean:
        left = max(left - wanted, 0.0)
        stock_line.append(round(left, 1))
    advice = row.advice
    return {
        "past_days": [d.isoformat() for d in past],
        "past": list(past.values()),
        "past_stock": past_stock,
        "reorder_point": advice.reorder_point,
        "days": [(today + timedelta(days=i)).isoformat() for i in range(len(mean))],
        "mean": mean,
        "low": forecast.low[window],
        "high": forecast.high[window],
        "stock": stock_line,
        "on_hand": row.on_hand,
        "today": today.isoformat(),
        "lead_days": product.lead_days,
        "stockout_on": advice.stockout_on.isoformat() if advice.stockout_on else None,
        "order_by": advice.order_by.isoformat() if advice.order_by else None,
        "band": f"{forecasting.BAND:.0%}",
    }


def _context(request: AppRequest, product: Product) -> dict[str, Any]:
    warehouses = active_warehouses()
    advice = {row.warehouse.pk: row for row in analysis.replenishment(products=[product.pk])}
    levels = {level.warehouse_id: level.quantity for level in product.levels.all()}
    chosen = chosen_warehouse(request.GET, warehouses)
    if chosen is None and warehouses:
        # Without a choice, show the warehouse that needs attention first.
        chosen = next((row.warehouse for row in advice.values()), warehouses[0])
    row = advice.get(chosen.pk) if chosen else None
    return {
        "product": product,
        "warehouse": chosen,
        "sites": [(w, levels.get(w.pk, 0), advice.get(w.pk)) for w in warehouses],
        "total": sum(levels.values()),
        "row": row,
        "chart": forecast_chart(product, row, chosen) if chosen else None,
        "movable": bool(request.access.warehouse_ids),
    }


@page()
def detail(request: AppRequest, pk: int) -> HttpResponse:
    """Everything about one product."""
    product = _get(pk)
    waiting = (
        product.order_lines.filter(order__status__in=("draft", "sent", "partial"))
        .select_related("order__supplier", "order__warehouse")
        .order_by("order__expected_on")
    )
    today = timezone.localdate()
    open_lines = [
        {"line": line, "is_late": bool(line.order.expected_on and line.order.expected_on < today)}
        for line in waiting
        if line.quantity_open
    ]
    context = _context(request, product) | {"open_lines": open_lines}
    return render(request, "products/detail.html", context)


@page()
def stock_panel(request: AppRequest, pk: int) -> HttpResponse:
    """Quantities, advice and chart. Reloaded after every movement."""
    return render(request, "products/_stock.html", _context(request, _get(pk)))


@page()
def ledger(request: AppRequest, pk: int) -> HttpResponse:
    """Movements that add up to the quantity on the screen."""
    product = _get(pk)
    warehouses = active_warehouses()
    warehouse = chosen_warehouse(request.GET, warehouses)
    lines = paginate(request, stock.stock_card(product, warehouse), 25)
    total = product.levels.filter(**({"warehouse": warehouse} if warehouse else {})).aggregate(
        total=Coalesce(Sum("quantity"), 0)
    )["total"]
    context = {
        "product": product,
        "warehouse": warehouse,
        "warehouses": warehouses,
        "results": lines,
        "total": total,
    }
    return render(request, "products/_ledger.html", context)


def _save(request: AppRequest, instance: Product | None) -> HttpResponse:
    before = audit.snapshot(instance, AUDITED) if instance else {}
    form = ProductForm(request.POST or None, request.FILES or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            product = form.save()
            changes = audit.difference(before, audit.snapshot(product, AUDITED))
            if instance is None:
                audit.record(request.user, "created", product)
            elif changes:
                audit.record(request.user, "changed", product, changes)
        return redirect(product)
    status = 422 if request.method == "POST" else 200
    return render(request, "products/form.html", {"form": form, "product": instance}, status=status)


@page(Action.MANAGE_CATALOGUE)
def create(request: AppRequest) -> HttpResponse:
    """New product."""
    return _save(request, None)


@page(Action.MANAGE_CATALOGUE)
def edit(request: AppRequest, pk: int) -> HttpResponse:
    """Change the catalogue data of a product."""
    return _save(request, _get(pk))


@page()
def photo(request: AppRequest, pk: int) -> FileResponse:
    """Uploaded picture. It is only served to people who are signed in."""
    product = get_object_or_404(Product.objects.exclude(photo=""), pk=pk)
    try:
        response = FileResponse(product.photo.open("rb"))
    except FileNotFoundError as error:
        raise Http404 from error
    response["Cache-Control"] = "private, max-age=3600"
    return response


PIXELS_PER_MM = 96 / 25.4


def barcode_svg(code: str) -> SafeString:
    """EAN-13 when the number is one, Code 128 otherwise."""
    is_ean = (
        code.isdecimal()
        and len(code) == EAN_LENGTH
        and barcode.get("ean13", code).get_fullcode() == code
    )
    drawing = barcode.get("ean13" if is_ean else "code128", code, writer=barcode.writer.SVGWriter())
    output = io.BytesIO()
    drawing.write(
        output, {"module_height": 9, "font_size": 7, "text_distance": 3.4, "quiet_zone": 2}
    )
    text = output.getvalue().decode()
    drawn = text[text.index("<svg") :]
    # The library gives a size in millimetres and no view box, so the drawing would not scale.
    size = re.search(r'width="([\d.]+)mm" height="([\d.]+)mm"', drawn)
    if size:
        width, height = (round(float(side) * PIXELS_PER_MM, 2) for side in size.groups())
        drawn = drawn.replace("<svg", f'<svg viewBox="0 0 {width} {height}"', 1)
    # Produced by the library from a validated number, without any text of a person.
    return mark_safe(drawn)  # noqa: S308


def qr_svg(code: str) -> SafeString:
    """QR code with the same number."""
    return mark_safe(  # noqa: S308 - drawn by the library
        segno.make(code, error="m").svg_inline(scale=2, border=1, omitsize=True)
    )


@page()
def labels(request: AppRequest) -> HttpResponse:
    """Printable labels for the chosen products."""
    ids = [pk for text in request.GET.getlist("id") if (pk := as_id(text))][:MAX_LABELS]
    chosen = list(Product.objects.filter(pk__in=ids))
    drawn: list[dict[str, Any]] = [
        {"product": p, "barcode": barcode_svg(p.barcode), "qr": qr_svg(p.barcode)} for p in chosen
    ]
    copies = request.GET.get("copies", "1")
    count = min(max(int(copies), 1), 30) if copies.isdecimal() else 1
    context = {
        "labels": [label for label in drawn for _ in range(count)][: MAX_LABELS * 2],
        "chosen": chosen,
        "copies": count,
        "categories": Category.objects.all(),
        "candidates": filtered(request)[:40],
    }
    return render(request, "products/labels.html", context)
