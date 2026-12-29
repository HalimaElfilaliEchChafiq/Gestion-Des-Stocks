"""The only things the assistant can do. Every function reads, none of them writes.

The language model never sees the database and never writes SQL. It chooses one of these functions
and its arguments; the arguments are validated here like any other user input.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from difflib import get_close_matches
from typing import Any, Literal

from django.conf import settings
from django.db.models import F, Q, QuerySet, Sum
from django.urls import reverse
from django.utils import timezone
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from inventory.models import (
    Category,
    MovementFlag,
    Product,
    PurchaseOrder,
    StockLevel,
    StockMovement,
    Supplier,
    Warehouse,
)
from inventory.services import analysis
from inventory.services.planning import Urgency

MAX_ROWS = 50


class ToolError(Exception):
    """The arguments make no sense. The text is written for the model and for the person."""


@dataclass(frozen=True, slots=True)
class Result:
    """Rows with a one-sentence summary written without any model."""

    title: str
    summary: str
    columns: tuple[str, ...]
    rows: list[dict[str, Any]]
    total: int = 0
    # Address of the page behind each row.
    links: list[str] = field(default_factory=list)

    def for_model(self, limit: int = 20) -> dict[str, Any]:
        """Compact form for the language model."""
        return {
            "summary": self.summary,
            "rows_in_total": self.total or len(self.rows),
            "rows": self.rows[:limit],
        }


class Arguments(BaseModel):
    """Base of all argument lists: unknown names are refused."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


WarehouseName = Field(
    default=None, description="Name of one warehouse. Leave out for all warehouses."
)
ProductName = Field(description="SKU, barcode or name of one product")


@dataclass(frozen=True, slots=True)
class Tool:
    """A function the model can choose."""

    name: str
    description: str
    arguments: type[Arguments]
    function: Callable[[Any], Result]

    def schema(self) -> dict[str, Any]:
        """Description in the common function-calling format."""
        parameters = self.arguments.model_json_schema()
        parameters.pop("title", None)
        parameters.pop("description", None)
        for item in parameters.get("properties", {}).values():
            item.pop("title", None)
            # "Text or nothing" confuses small models. An argument may simply be left out.
            if "anyOf" in item:
                item.update(item.pop("anyOf")[0])
                item.pop("default", None)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": parameters,
            },
        }

    def call(self, arguments: dict[str, Any]) -> Result:
        """Validate the arguments and run the function."""
        given = (
            {k: v for k, v in arguments.items() if v is not None and v != ""} if arguments else {}
        )
        try:
            parsed = self.arguments.model_validate(given)
        except ValidationError as error:
            problems = "; ".join(
                f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()
            )
            raise ToolError(f"Invalid arguments: {problems}") from error
        return self.function(parsed)


TOOLS: dict[str, Tool] = {}


def tool[A: Arguments](
    arguments: type[A],
) -> Callable[[Callable[[A], Result]], Callable[[A], Result]]:
    """Register a function. Its docstring is what the model reads."""

    def register(function: Callable[[A], Result]) -> Callable[[A], Result]:
        name = function.__name__
        TOOLS[name] = Tool(name, " ".join((function.__doc__ or "").split()), arguments, function)
        return function

    return register


# Names given by people -----------------------------------------------------------------------


def plain(text: str) -> str:
    """Lower case without accents: people type Fes for Fès."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold().strip()


def _named[M: (Warehouse, Supplier, Category)](
    model: type[M], text: str | None, label: str
) -> M | None:
    if not text or plain(text) in {"all", "any", "both"}:
        return None
    options = {plain(item.name): item for item in model._default_manager.all()}
    wanted = plain(text).removesuffix(" warehouse")
    if wanted in options:
        return options[wanted]
    partial = [item for name, item in options.items() if wanted in name or name in wanted]
    if len(partial) == 1:
        return partial[0]
    near = get_close_matches(wanted, list(options), n=1, cutoff=0.7)
    if near:
        return options[near[0]]
    names = ", ".join(sorted(item.name for item in options.values()))
    raise ToolError(f"There is no {label} called {text!r}. Existing: {names}.")


def search(text: str) -> QuerySet[Product]:
    """Products whose SKU, barcode or name contains every word."""
    query = Q()
    for word in text.replace(",", " ").split():
        singular = word[:-1] if word.endswith("s") and len(word) > 3 else word  # noqa: PLR2004
        query &= (
            Q(name__icontains=singular)
            | Q(sku__icontains=word)
            | Q(barcode=word)
            | Q(category__name__icontains=singular)
        )
    return Product.objects.filter(query, is_active=True).select_related("supplier", "category")


def _product(text: str) -> Product:
    exact = Product.objects.select_related("supplier", "category").filter(
        Q(sku__iexact=text) | Q(barcode=text) | Q(name__iexact=text)
    )
    if found := exact.first():
        return found
    matches = list(search(text)[:MAX_ROWS])
    if len(matches) > 1:
        # "EP 2" also finds the SKU LUB-G02: prefer names that hold every word as a word.
        words = set(re.findall(r"\w+", plain(text)))
        named = [p for p in matches if words <= set(re.findall(r"\w+", plain(p.name)))]
        matches = named or matches
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ToolError(f"No product matches {text!r}.")
    names = "; ".join(f"{p.sku} {p.name}" for p in matches[:5])
    raise ToolError(f"Several products match {text!r}: {names}. Use the SKU.")


def _money(value: Decimal | float) -> str:
    return f"{value:,.0f} {settings.CURRENCY}"


def _where(warehouse: Warehouse | None) -> str:
    return f"in {warehouse.name}" if warehouse else "in all warehouses"


def _products(number: int, one: str, many: str) -> str:
    """A count of products with the verb that belongs to it."""
    return f"1 product {one}" if number == 1 else f"{number} products {many}"


def _pieces(number: int) -> str:
    return f"{number:,} piece" + ("" if number == 1 else "s")


# Functions -----------------------------------------------------------------------------------


class FindProducts(Arguments):
    """Arguments."""

    words: str = Field(description="Words of the product name, category or SKU")


@tool(FindProducts)
def find_products(args: FindProducts) -> Result:
    """List products by words of their name or category, with prices, supplier and total stock.
    Use it when several products may match. For the quantity, the place or the duration of the
    stock of one product, use stock_of_product.
    """
    found = search(args.words).annotate(stock=Sum("levels__quantity")).order_by("name")
    total = found.count()
    if total == 1:
        return stock_of_product(OneProduct(product=found[0].sku))
    rows = [
        {
            "sku": p.sku,
            "product": p.name,
            "stock": p.stock or 0,
            "unit cost": float(p.unit_cost),
            "sale price": float(p.sale_price),
            "supplier": p.supplier.name,
        }
        for p in found[:MAX_ROWS]
    ]
    return Result(
        f"Products matching {args.words!r}",
        f"{_products(total, 'matches', 'match')} {args.words!r}.",
        ("sku", "product", "stock", "unit cost", "sale price", "supplier"),
        rows,
        total,
        [p.get_absolute_url() for p in found[:MAX_ROWS]],
    )


class OneProduct(Arguments):
    """Arguments."""

    product: str = ProductName


@tool(OneProduct)
def stock_of_product(args: OneProduct) -> Result:
    """Stock of one product in each warehouse and how long it lasts: pieces on the shelf, on order,
    reorder point, days of cover, date it runs out and quantity to order now.
    """
    product = _product(args.product)
    advice = {row.warehouse.pk: row for row in analysis.replenishment(products=[product.pk])}
    levels = StockLevel.objects.filter(product=product).select_related("warehouse")
    rows: list[dict[str, Any]] = []
    for level in levels:
        row = advice.get(level.warehouse_id)
        rows.append(
            {
                "warehouse": level.warehouse.name,
                "on hand": level.quantity,
                "on order": row.on_order if row else 0,
                "reorder point": row.advice.reorder_point if row else None,
                "days of cover": _round(row.advice.days_of_cover) if row else None,
                "runs out on": _day(row.advice.stockout_on) if row else None,
                "order now": row.advice.suggested_quantity if row else 0,
            }
        )
    total = sum(int(row["on hand"] or 0) for row in rows)
    parts = ", ".join(f"{row['on hand']:,} in {row['warehouse']}" for row in rows)
    return Result(
        f"{product.sku} {product.name}",
        f"{product.name} ({product.sku}): {_pieces(total)} in stock ({parts}).",
        tuple(rows[0]) if rows else (),
        rows,
        links=[product.get_absolute_url()] * len(rows),
    )


def _round(value: float | None) -> int | None:
    return None if value is None else int(value)


def _day(value: Any) -> str | None:
    return value.isoformat() if value else None


class RunningOut(Arguments):
    """Arguments."""

    days: int = Field(default=14, ge=1, le=60, description="Look this many days ahead")
    warehouse: str | None = WarehouseName


@tool(RunningOut)
def products_running_out(args: RunningOut) -> Result:
    """Products that are empty now or will run out within the given number of days, from the demand
    forecast. Use it for shortages, stock-outs and products at risk.
    """
    warehouse = _named(Warehouse, args.warehouse, "warehouse")
    limit = timezone.localdate() + timedelta(days=args.days)
    found = [
        row
        for row in analysis.replenishment(warehouse=warehouse)
        if row.advice.stockout_on and row.advice.stockout_on <= limit
    ]
    found.sort(key=lambda row: (row.advice.stockout_on, row.product.sku))
    rows = [
        {
            "sku": row.product.sku,
            "product": row.product.name,
            "warehouse": row.warehouse.name,
            "on hand": row.on_hand,
            "runs out on": _day(row.advice.stockout_on),
            "on order": row.on_order,
            "order now": row.advice.suggested_quantity,
        }
        for row in found[:MAX_ROWS]
    ]
    empty = sum(row.on_hand == 0 for row in found)
    text = f"{_products(len(found), 'runs', 'run')} out within {args.days} days {_where(warehouse)}"
    waiting = sum(row.on_order > 0 for row in found)
    return Result(
        f"Running out within {args.days} days",
        f"{text}{f'; {empty} of them already empty' if empty else ''}."
        f"{f' For {waiting} of them an order is on its way.' if waiting else ''}",
        ("sku", "product", "warehouse", "on hand", "runs out on", "on order", "order now"),
        rows,
        len(found),
        [row.product.get_absolute_url() for row in found[:MAX_ROWS]],
    )


class Suggestions(Arguments):
    """Arguments."""

    warehouse: str | None = WarehouseName
    supplier: str | None = Field(default=None, description="Only products of this supplier")


@tool(Suggestions)
def reorder_suggestions(args: Suggestions) -> Result:
    """What to order or buy today: products, supplier, pieces, and the cost of today's orders. This
    only reads the advice.
    """
    warehouse = _named(Warehouse, args.warehouse, "warehouse")
    supplier = _named(Supplier, args.supplier, "supplier")
    found = [
        row
        for row in analysis.replenishment(warehouse=warehouse)
        if row.advice.needs_order and (supplier is None or row.product.supplier_id == supplier.pk)
    ]
    rows = [
        {
            "sku": row.product.sku,
            "product": row.product.name,
            "supplier": row.product.supplier.name,
            "warehouse": row.warehouse.name,
            "on hand": row.on_hand,
            "order": row.advice.suggested_quantity,
            "cost": float(row.value),
        }
        for row in found[:MAX_ROWS]
    ]
    cost = sum((row.value for row in found), Decimal(0))
    origin = f" from {supplier.name}" if supplier else ""
    return Result(
        "Order today",
        f"{_products(len(found), 'to order', 'to order')} today{origin} {_where(warehouse)}, "
        f"for {_money(cost)}.",
        ("sku", "product", "supplier", "warehouse", "on hand", "order", "cost"),
        rows,
        len(found),
        [row.product.get_absolute_url() for row in found[:MAX_ROWS]],
    )


class OnlyWarehouse(Arguments):
    """Arguments."""

    warehouse: str | None = WarehouseName


@tool(OnlyWarehouse)
def excess_stock(args: OnlyWarehouse) -> Result:
    """Products with far too much stock: more than six months of demand, or no demand at all. Use it
    for overstock, slow movers and money asleep on the shelves.
    """
    warehouse = _named(Warehouse, args.warehouse, "warehouse")
    found = [
        row
        for row in analysis.replenishment(warehouse=warehouse)
        if row.advice.urgency in {Urgency.EXCESS, Urgency.NO_DEMAND} and row.on_hand > 0
    ]
    found.sort(key=lambda row: -row.on_hand * row.product.unit_cost)
    rows = [
        {
            "sku": row.product.sku,
            "product": row.product.name,
            "warehouse": row.warehouse.name,
            "on hand": row.on_hand,
            "days of cover": _round(row.advice.days_of_cover),
            "value": float(row.on_hand * row.product.unit_cost),
        }
        for row in found[:MAX_ROWS]
    ]
    value = sum((row.on_hand * row.product.unit_cost for row in found), Decimal(0))
    return Result(
        "Too much stock",
        f"{_products(len(found), 'has', 'have')} too much stock {_where(warehouse)}, "
        f"worth {_money(value)}.",
        ("sku", "product", "warehouse", "on hand", "days of cover", "value"),
        rows,
        len(found),
        [row.product.get_absolute_url() for row in found[:MAX_ROWS]],
    )


class Ranking(Arguments):
    """Arguments."""

    days: int = Field(default=30, ge=1, le=365, description="Length of the period that ends today")
    warehouse: str | None = WarehouseName
    category: str | None = Field(default=None, description="Only this product category")
    by: Literal["pieces", "revenue"] = Field(
        default="pieces", description="Leave out unless revenue or money is asked"
    )
    order: Literal["best", "worst"] = "best"
    limit: int = Field(default=10, ge=1, le=MAX_ROWS)


@tool(Ranking)
def best_sellers(args: Ranking) -> Result:
    """Ranking of products by pieces sold or by revenue over a period, best or worst first, for one
    category or warehouse if wanted.
    """
    warehouse = _named(Warehouse, args.warehouse, "warehouse")
    category = _named(Category, args.category, "category")
    sales = Q(
        movements__kind=StockMovement.Kind.SALE,
        movements__occurred_at__gte=timezone.now() - timedelta(days=args.days),
    )
    if warehouse:
        sales &= Q(movements__warehouse=warehouse)
    products = Product.objects.filter(is_active=True)
    if category:
        products = products.filter(category=category)
    ranked = products.annotate(moved=Sum("movements__quantity", filter=sales)).values(
        "pk", "sku", "name", "sale_price", "moved"
    )
    data: list[dict[str, Any]] = [
        {
            "pk": row["pk"],
            "sku": row["sku"],
            "product": row["name"],
            "pieces": -(row["moved"] or 0),
            "revenue": float(-(row["moved"] or 0) * row["sale_price"]),
        }
        for row in ranked
    ]
    data.sort(key=lambda row: (row[args.by], row["sku"]), reverse=args.order == "best")
    pieces, revenue = sum(row["pieces"] for row in data), sum(row["revenue"] for row in data)
    top = data[: args.limit]
    links = [reverse("product_detail", args=[row.pop("pk")]) for row in top]
    first = (
        f"{top[0]['product']} is {'first' if args.order == 'best' else 'last'}" if top else "None"
    )
    amount = "0 pieces"
    if top:
        revenue_first = args.by == "revenue"
        amount = _money(top[0]["revenue"]) if revenue_first else _pieces(top[0]["pieces"])
    group = f" of {category.name}" if category else ""
    return Result(
        f"{args.order.title()} sellers, last {args.days} days",
        f"{pieces:,} pieces{group} sold {_where(warehouse)} in the last {args.days} days, "
        f"for {_money(revenue)}. {first} with {amount}.",
        ("sku", "product", "pieces", "revenue"),
        top,
        len(data),
        links,
    )


class ProductPeriod(Arguments):
    """Arguments."""

    product: str = ProductName
    days: int = Field(default=30, ge=1, le=365, description="Length of the period that ends today")


@tool(ProductPeriod)
def sales_of_product(args: ProductPeriod) -> Result:
    """Total pieces of one product sold in a past period, with revenue, by warehouse. Use it for how
    many were sold or went out. It is not a list of lines.
    """
    product = _product(args.product)
    totals = (
        StockMovement.objects.filter(
            product=product,
            kind=StockMovement.Kind.SALE,
            occurred_at__gte=timezone.now() - timedelta(days=args.days),
        )
        .order_by()
        .values("warehouse__name")
        .annotate(pieces=-Sum("quantity"))
        .order_by("warehouse__name")
    )
    rows = [
        {
            "warehouse": row["warehouse__name"],
            "pieces": row["pieces"],
            "revenue": float(row["pieces"] * product.sale_price),
        }
        for row in totals
    ]
    pieces = sum(row["pieces"] for row in rows)
    return Result(
        f"Sales of {product.sku}, last {args.days} days",
        f"{_pieces(pieces)} of {product.name} ({product.sku}) sold in the last {args.days} days, "
        f"for {_money(pieces * product.sale_price)}.",
        ("warehouse", "pieces", "revenue"),
        rows,
        links=[product.get_absolute_url()] * len(rows),
    )


class ProductAhead(Arguments):
    """Arguments."""

    product: str = ProductName
    days: int = Field(default=30, ge=1, le=60, description="Number of days ahead")


@tool(ProductAhead)
def demand_forecast(args: ProductAhead) -> Result:
    """Expected future demand of one product for the coming days, by warehouse."""
    product = _product(args.product)
    record = analysis.latest_run()
    today = timezone.localdate()
    rows = []
    for item in product.forecasts.filter(run=record).select_related("warehouse", "run"):
        window = analysis.upcoming(item, item.run.history_until, today)
        rows.append(
            {
                "warehouse": item.warehouse.name,
                "expected pieces": round(sum(item.mean[window][: args.days])),
            }
        )
    total = sum(int(row["expected pieces"]) for row in rows)
    return Result(
        f"Forecast of {product.sku}, next {args.days} days",
        f"Expected demand for {product.name} ({product.sku}) over the next {args.days} days: "
        f"{_pieces(total)}.",
        ("warehouse", "expected pieces"),
        rows,
        links=[product.get_absolute_url()] * len(rows),
    )


class Movements(Arguments):
    """Arguments."""

    product: str | None = Field(default=None, description="SKU or name of one product")
    warehouse: str | None = WarehouseName
    kind: Literal["receipt", "sale", "issue", "transfer", "adjustment", "return"] | None = Field(
        default=None,
        description="Set it whenever the question names a type: receipt = received, sale = sold, "
        "issue = internal use, "
        "transfer = moved between warehouses, adjustment = correction after a count",
    )
    person: str | None = Field(default=None, description="Name of the person who recorded them")
    days: int = Field(default=30, ge=1, le=365)


@tool(Movements)
def recent_movements(args: Movements) -> Result:
    """Lines of the stock ledger, newest first: who moved what, when, where and why. Can be filtered
    by product, warehouse, kind of movement, person and period.
    """
    movements = StockMovement.objects.filter(
        occurred_at__gte=timezone.now() - timedelta(days=args.days)
    )
    if args.product:
        movements = movements.filter(product=_product(args.product))
    if warehouse := _named(Warehouse, args.warehouse, "warehouse"):
        movements = movements.filter(warehouse=warehouse)
    if args.kind == "transfer":
        movements = movements.filter(kind__startswith="transfer")
    elif args.kind:
        movements = movements.filter(kind=args.kind)
    if args.person:
        for word in args.person.split():
            movements = movements.filter(
                Q(recorded_by__first_name__iexact=word)
                | Q(recorded_by__last_name__iexact=word)
                | Q(recorded_by__username__iexact=word)
            )
    total = movements.count()
    shown = list(movements.select_related("product", "warehouse", "recorded_by")[:MAX_ROWS])
    rows: list[dict[str, Any]] = [
        {
            "time": timezone.localtime(m.occurred_at).strftime("%Y-%m-%d %H:%M"),
            "sku": m.product.sku,
            "product": m.product.name,
            "warehouse": m.warehouse.name,
            "kind": m.get_kind_display(),
            "quantity": m.quantity,
            "person": m.recorded_by.get_full_name() or m.recorded_by.username,
            "reason": m.reason,
        }
        for m in shown
    ]
    latest = ""
    if rows:
        first = rows[0]
        latest = (
            f" The latest: {first['kind'].lower()} of {first['quantity']:+d} on {first['time']}"
            f" by {first['person']}."
        )
    return Result(
        "Stock movements",
        f"{total:,} movements in the last {args.days} days.{latest}",
        ("time", "sku", "product", "warehouse", "kind", "quantity", "person", "reason"),
        rows,
        total,
        [m.product.get_absolute_url() for m in shown],
    )


class Orders(Arguments):
    """Arguments."""

    status: Literal["open", "late", "draft", "sent", "partial", "received", "cancelled"] = Field(
        default="open", description="open = sent or partially received; late = open and overdue"
    )
    supplier: str | None = Field(default=None, description="Only this supplier")


@tool(Orders)
def purchase_orders(args: Orders) -> Result:
    """Purchase orders with supplier, status, expected delivery date and value."""
    today = timezone.localdate()
    orders = PurchaseOrder.objects.select_related("supplier", "warehouse").prefetch_related("lines")
    if args.status in {"open", "late"}:
        orders = orders.filter(status__in=PurchaseOrder.OPEN).order_by("expected_on", "pk")
        if args.status == "late":
            orders = orders.filter(expected_on__lt=today)
    else:
        orders = orders.filter(status=args.status)
    if supplier := _named(Supplier, args.supplier, "supplier"):
        orders = orders.filter(supplier=supplier)
    total = orders.count()
    shown = list(orders[:MAX_ROWS])
    rows = [
        {
            "order number": order.number,
            "supplier": order.supplier.name,
            "warehouse": order.warehouse.name,
            "status": order.get_status_display(),
            "expected": _day(order.expected_on),
            "days late": max((today - order.expected_on).days, 0)
            if order.is_open and order.expected_on
            else 0,
            "value": float(order.total),
        }
        for order in shown
    ]
    origin = f" from {supplier.name}" if supplier else ""
    noun = "purchase order" if total == 1 else "purchase orders"
    return Result(
        f"Purchase orders: {args.status}",
        f"{total:,} {args.status} {noun}{origin}.",
        ("order number", "supplier", "warehouse", "status", "expected", "days late", "value"),
        rows,
        total,
        [order.get_absolute_url() for order in shown],
    )


class Value(Arguments):
    """Arguments."""

    group_by: Literal["warehouse", "category", "supplier"] = Field(
        default="warehouse", description="Leave out for the total of the company"
    )
    warehouse: str | None = WarehouseName


@tool(Value)
def stock_value(args: Value) -> Result:
    """What the stock is worth: the total, and the value and pieces of each warehouse, category or
    supplier, highest first. Also for questions such as which category holds the most money.
    """
    path = {
        "warehouse": "warehouse__name",
        "category": "product__category__name",
        "supplier": "product__supplier__name",
    }[args.group_by]
    levels = StockLevel.objects.all()
    if warehouse := _named(Warehouse, args.warehouse, "warehouse"):
        levels = levels.filter(warehouse=warehouse)
    totals = (
        levels.order_by()
        .values(path)
        .annotate(pieces=Sum("quantity"), value=Sum(F("quantity") * F("product__unit_cost")))
        .order_by("-value")
    )
    rows = [
        {args.group_by: row[path], "pieces": row["pieces"], "value": float(row["value"] or 0)}
        for row in totals
    ]
    value = sum(float(row["value"]) for row in rows)
    first = (
        f" {rows[0][args.group_by]} holds the most: {_money(float(rows[0]['value']))}."
        if rows
        else ""
    )
    return Result(
        f"Stock value by {args.group_by}",
        f"The stock {_where(warehouse)} is worth {_money(value)}.{first}",
        (args.group_by, "pieces", "value"),
        rows,
        links=[reverse("product_list")] * len(rows),
    )


class Classes(Arguments):
    """Arguments."""

    abc: Literal["A", "B", "C"] | None = Field(
        default=None, description="A = highest yearly value, C = lowest"
    )
    xyz: Literal["X", "Y", "Z"] | None = Field(
        default=None, description="X = regular demand, Z = irregular demand"
    )


@tool(Classes)
def product_classes(args: Classes) -> Result:
    """Products by importance (ABC class) and regularity of demand (XYZ class)."""
    products = Product.objects.filter(is_active=True, classification__isnull=False)
    if args.abc:
        products = products.filter(classification__abc=args.abc)
    if args.xyz:
        products = products.filter(classification__xyz=args.xyz)
    products = products.select_related("classification").order_by("-classification__yearly_value")
    total = products.count()
    shown = list(products[:MAX_ROWS])
    rows = [
        {
            "sku": p.sku,
            "product": p.name,
            "class": f"{p.classification.abc}{p.classification.xyz}",
            "yearly value": float(p.classification.yearly_value),
        }
        for p in shown
    ]
    label = f"{args.abc or ''}{args.xyz or ''}"
    top = f" The first is {rows[0]['product']} ({rows[0]['sku']})." if rows else ""
    return Result(
        f"Class {label}" if label else "Product classes",
        f"{total} products{f' in class {label}' if label else ''}.{top}",
        ("sku", "product", "class", "yearly value"),
        rows,
        total,
        [p.get_absolute_url() for p in shown],
    )


class Nothing(Arguments):
    """No arguments."""


@tool(Nothing)
def unusual_movements(args: Nothing) -> Result:
    """Recent movements whose quantity is far above what is typical for the product: possible typing
    errors or exceptional sales.
    """
    flags = MovementFlag.objects.select_related(
        "movement__product", "movement__warehouse", "movement__recorded_by"
    ).order_by("-movement__occurred_at")
    shown = list(flags[:MAX_ROWS])
    rows = [
        {
            "time": timezone.localtime(f.movement.occurred_at).strftime("%Y-%m-%d %H:%M"),
            "sku": f.movement.product.sku,
            "product": f.movement.product.name,
            "warehouse": f.movement.warehouse.name,
            "quantity": f.movement.quantity,
            "typical": f.typical_quantity,
            "person": f.movement.recorded_by.get_full_name(),
        }
        for f in shown
    ]
    total = flags.count()
    return Result(
        "Unusual movements",
        f"{total} unusual movements in the last {analysis.FLAG_DAYS} days.",
        ("time", "sku", "product", "warehouse", "quantity", "typical", "person"),
        rows,
        total,
        [f.movement.product.get_absolute_url() for f in shown],
    )


class OneSupplier(Arguments):
    """Arguments."""

    supplier: str | None = Field(default=None, description="Leave out for all suppliers")


@tool(OneSupplier)
def suppliers(args: OneSupplier) -> Result:
    """Delivery time in days, contact and number of products of every supplier, fastest first. Call
    it for every question about delivery times or about which supplier is fastest or slowest.
    """
    chosen = _named(Supplier, args.supplier, "supplier")
    found = [chosen] if chosen else list(Supplier.objects.order_by("lead_time_days", "name"))
    products = Counter(Product.objects.order_by().values_list("supplier", flat=True))
    rows = [
        {
            "supplier": s.name,
            "lead time in days": s.lead_time_days,
            "products": products[s.pk],
            "email": s.email,
        }
        for s in found
    ]
    text = (
        f"{chosen.name} delivers in about {chosen.lead_time_days} days."
        if chosen
        else f"{len(rows)} suppliers. The fastest is {rows[0]['supplier']}"
        f" with {rows[0]['lead time in days']} days."
        if rows
        else "No suppliers."
    )
    return Result("Suppliers", text, ("supplier", "lead time in days", "products", "email"), rows)
