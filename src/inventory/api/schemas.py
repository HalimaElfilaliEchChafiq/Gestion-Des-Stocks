"""Shapes of the REST API. Money is sent as text, so that no digit is lost."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self

from ninja import ModelSchema, Schema
from pydantic import Field, PlainSerializer, model_validator

from inventory.models import Category, Product, PurchaseOrder, Supplier, Warehouse
from inventory.services.stock import MAX_QUANTITY

Money = Annotated[Decimal, PlainSerializer(str, return_type=str)]
Pieces = Annotated[int, Field(ge=1, le=MAX_QUANTITY)]


class Problem(Schema):
    """Every error has this form."""

    detail: str


class WarehouseOut(ModelSchema):
    """A place that holds stock."""

    class Meta:
        model = Warehouse
        fields = ("code", "name", "city")


class SupplierOut(ModelSchema):
    """A supplier and its usual delivery time."""

    class Meta:
        model = Supplier
        fields = ("code", "name", "email", "lead_time_days")


class CategoryOut(ModelSchema):
    """A product category."""

    class Meta:
        model = Category
        fields = ("name", "description")


class StockOut(Schema):
    """Pieces in one warehouse."""

    warehouse: str = Field(description="Warehouse code")
    quantity: int


class ProductOut(Schema):
    """A product with its stock."""

    sku: str
    barcode: str
    name: str
    category: str = Field(alias="category.name")
    supplier: str = Field(alias="supplier.code")
    unit_cost: Money
    sale_price: Money
    lead_time_days: int = Field(alias="lead_days")
    min_order_qty: int
    pack_size: int
    is_active: bool
    stock: list[StockOut]

    @staticmethod
    def resolve_stock(product: Product) -> list[dict[str, object]]:
        """Stock levels, one per warehouse."""
        return [
            {"warehouse": level.warehouse.code, "quantity": level.quantity}
            for level in product.levels.all()
        ]


class MovementOut(Schema):
    """One line of the ledger."""

    id: int
    sku: str = Field(alias="product.sku")
    warehouse: str = Field(alias="warehouse.code")
    kind: str
    quantity: int = Field(description="Signed: negative removes stock")
    balance_after: int
    occurred_at: datetime
    recorded_by: str = Field(alias="recorded_by.username")
    reason: str
    reference: str


class MovementIn(Schema):
    """A movement to record."""

    sku: str
    warehouse: str = Field(description="Warehouse code")
    kind: Literal["receipt", "sale", "issue", "return", "transfer", "count"]
    quantity: Annotated[int, Field(ge=0, le=MAX_QUANTITY)] = Field(
        description="Pieces, always positive. For a count: the counted quantity."
    )
    to_warehouse: str = Field(default="", description="Only for a transfer: receiving warehouse")
    reason: str = Field(default="", max_length=200, description="Required for a count")
    reference: str = Field(default="", max_length=40)

    @model_validator(mode="after")
    def complete(self) -> Self:
        """Each kind needs its own fields."""
        if self.kind != "count" and self.quantity < 1:
            raise ValueError("The quantity must be at least 1.")
        if self.kind == "transfer" and not self.to_warehouse:
            raise ValueError("A transfer needs to_warehouse.")
        return self


class AdviceOut(Schema):
    """What to order, and why."""

    sku: str
    name: str
    supplier: str
    warehouse: str
    urgency: str
    on_hand: int
    on_order: int
    expected_per_day: float
    reorder_point: int
    safety_stock: int
    stockout_on: date | None
    suggested_quantity: int
    cost: Money


class ForecastOut(Schema):
    """Expected demand per day, with the 80 % band."""

    sku: str
    warehouse: str
    first_day: date
    expected: list[float]
    low: list[float]
    high: list[float]


class OrderLineIn(Schema):
    """One product of a new order."""

    sku: str
    quantity: Pieces


class OrderIn(Schema):
    """A draft purchase order."""

    supplier: str = Field(description="Supplier code")
    warehouse: str = Field(description="Warehouse code")
    lines: Annotated[list[OrderLineIn], Field(min_length=1, max_length=500)]


class OrderLineOut(Schema):
    """One product of an order."""

    sku: str = Field(alias="product.sku")
    ordered: int = Field(alias="quantity_ordered")
    received: int = Field(alias="quantity_received")
    unit_cost: Money


class OrderOut(Schema):
    """A purchase order."""

    number: str
    supplier: str = Field(alias="supplier.code")
    warehouse: str = Field(alias="warehouse.code")
    status: str
    expected_on: date | None
    total: Money
    lines: list[OrderLineOut]

    @staticmethod
    def resolve_lines(order: PurchaseOrder) -> list[object]:
        """Lines of the order."""
        return list(order.lines.all())


class DeliveryLine(Schema):
    """Pieces that arrived for one product."""

    sku: str
    quantity: Pieces


class DeliveryIn(Schema):
    """A delivery, complete or not. What is missing stays open."""

    lines: Annotated[list[DeliveryLine], Field(min_length=1, max_length=500)]
