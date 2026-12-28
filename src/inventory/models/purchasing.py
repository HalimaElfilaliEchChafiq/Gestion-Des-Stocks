"""Purchase orders."""

from datetime import date
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.urls import reverse

from .catalogue import Product, Supplier, Warehouse


class PurchaseOrder(models.Model):
    """An order to one supplier for one warehouse."""

    class Status(models.TextChoices):
        """Life of an order."""

        DRAFT = "draft", "Draft"
        SENT = "sent", "Sent"
        PARTIAL = "partial", "Partially received"
        RECEIVED = "received", "Received"
        CANCELLED = "cancelled", "Cancelled"

    OPEN = (Status.SENT, Status.PARTIAL)

    number = models.CharField(max_length=16, unique=True)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="orders")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="orders")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="orders"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    expected_on = models.DateField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["status", "-created_at"], name="order_status_idx")]

    def __str__(self) -> str:
        return self.number

    def get_absolute_url(self) -> str:
        """Address of the order page."""
        return reverse("order_detail", args=[self.pk])

    @property
    def is_open(self) -> bool:
        """True while a delivery is expected."""
        return self.status in self.OPEN

    @property
    def total(self) -> Decimal:
        """Value of the order. Prefetch `lines` before using it in a list."""
        return sum((line.amount for line in self.lines.all()), Decimal(0))

    def is_late(self, today: date) -> bool:
        """True when an open order has passed its expected date."""
        return self.is_open and self.expected_on is not None and self.expected_on < today


class PurchaseOrderLine(models.Model):
    """One product on an order."""

    order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="order_lines")
    quantity_ordered = models.PositiveIntegerField()
    quantity_received = models.PositiveIntegerField(default=0)
    unit_cost = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        ordering = ["product__name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["order", "product"], name="one_line_per_product"),
            models.CheckConstraint(
                condition=Q(quantity_ordered__gt=0), name="line_quantity_positive"
            ),
            models.CheckConstraint(
                condition=Q(quantity_received__lte=F("quantity_ordered")),
                name="line_not_over_received",
            ),
            models.CheckConstraint(condition=Q(unit_cost__gte=0), name="line_cost_not_negative"),
        ]

    def __str__(self) -> str:
        return f"{self.quantity_ordered} x {self.product_id}"

    @property
    def quantity_open(self) -> int:
        """Pieces that have not arrived yet."""
        return self.quantity_ordered - self.quantity_received

    @property
    def amount(self) -> Decimal:
        """Value of the line."""
        return self.quantity_ordered * self.unit_cost
