"""The stock ledger and the quantities derived from it."""

from typing import Any, NoReturn

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from .catalogue import Product, Warehouse


class LedgerImmutableError(RuntimeError):
    """Raised by any attempt to change or remove a recorded movement."""


class StockLevel(models.Model):
    """Quantity of one product in one warehouse.

    This row is the sum of the ledger, kept up to date by `inventory.services.stock` in the same
    transaction as the movement. Nothing else writes to it.
    """

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="levels")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="levels")
    quantity = models.IntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["warehouse__name"]
        constraints = [
            models.UniqueConstraint(fields=["product", "warehouse"], name="one_level_per_site"),
            models.CheckConstraint(condition=Q(quantity__gte=0), name="stock_never_negative"),
        ]

    def __str__(self) -> str:
        return f"{self.product_id} @ {self.warehouse_id}: {self.quantity}"


class MovementQuerySet(models.QuerySet["StockMovement"]):
    """Movements can be added and read, never changed."""

    def update(self, **kwargs: Any) -> NoReturn:
        """Refuse."""
        raise LedgerImmutableError("Stock movements cannot be changed. Record a correction.")

    def delete(self) -> NoReturn:
        """Refuse."""
        raise LedgerImmutableError("Stock movements cannot be deleted. Record a correction.")


class StockMovement(models.Model):
    """One line of the ledger: what moved, how many, where, when, who and why."""

    class Kind(models.TextChoices):
        """Reasons for which stock changes."""

        RECEIPT = "receipt", "Receipt"
        SALE = "sale", "Sale"
        ISSUE = "issue", "Internal use"
        TRANSFER_IN = "transfer_in", "Transfer in"
        TRANSFER_OUT = "transfer_out", "Transfer out"
        ADJUSTMENT = "adjustment", "Adjustment"
        RETURN = "return", "Customer return"

    INBOUND = (Kind.RECEIPT, Kind.TRANSFER_IN, Kind.RETURN)
    OUTBOUND = (Kind.SALE, Kind.ISSUE, Kind.TRANSFER_OUT)
    DEMAND = (Kind.SALE, Kind.ISSUE)

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="movements")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="movements")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    quantity = models.IntegerField(help_text="Signed: positive adds stock, negative removes it.")
    balance_after = models.IntegerField()
    occurred_at = models.DateTimeField(default=timezone.now)
    recorded_at = models.DateTimeField(default=timezone.now, editable=False)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="movements"
    )
    reason = models.CharField(max_length=200, blank=True)
    reference = models.CharField(max_length=40, blank=True, help_text="Order, invoice or count.")
    transfer_id = models.UUIDField(null=True, blank=True)
    order_line = models.ForeignKey(
        "PurchaseOrderLine",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="movements",
    )

    objects = MovementQuerySet.as_manager()

    class Meta:
        ordering = ["-occurred_at", "-pk"]
        indexes = [
            models.Index(
                fields=["product", "warehouse", "-occurred_at", "-id"], name="movement_card_idx"
            ),
            models.Index(fields=["-occurred_at", "-id"], name="movement_time_idx"),
            models.Index(fields=["kind", "occurred_at"], name="movement_kind_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(kind__in=["receipt", "transfer_in", "return"], quantity__gt=0)
                    | Q(kind__in=["sale", "issue", "transfer_out"], quantity__lt=0)
                    | (Q(kind="adjustment") & ~Q(quantity=0))
                ),
                name="movement_sign_matches_kind",
            ),
            models.CheckConstraint(
                condition=Q(balance_after__gte=0), name="movement_balance_not_negative"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} {self.quantity:+d}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Insert once; refuse any later change."""
        if self.pk is not None and not self._state.adding:
            raise LedgerImmutableError("Stock movements cannot be changed. Record a correction.")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> NoReturn:
        """Refuse."""
        raise LedgerImmutableError("Stock movements cannot be deleted. Record a correction.")


class LedgerRequest(models.Model):
    """A request that was already carried out, so that a repetition is not recorded twice."""

    key = models.CharField(max_length=64, unique=True, help_text="Chosen by the client.")
    digest = models.CharField(max_length=64, help_text="Hash of what was asked.")
    movement_ids = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.key
