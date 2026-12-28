"""Products and the places and companies around them."""

import re
from decimal import Decimal

from django.core.validators import (
    FileExtensionValidator,
    MaxValueValidator,
    MinValueValidator,
    RegexValidator,
)
from django.db import models
from django.db.models import Q
from django.urls import reverse

ZERO = Decimal(0)
# What a Code 128 barcode can carry.
PRINTABLE_CODE = re.compile(r"[ -~]+")
printable_code = RegexValidator(
    re.compile(rf"^{PRINTABLE_CODE.pattern}$"), "Use letters without accents, digits and signs."
)


class Warehouse(models.Model):
    """A site that holds stock."""

    code = models.CharField(max_length=8, unique=True)
    name = models.CharField(max_length=80, unique=True)
    city = models.CharField(max_length=80)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Supplier(models.Model):
    """A company that delivers products."""

    code = models.CharField(max_length=12, unique=True)
    name = models.CharField(max_length=120, unique=True)
    email = models.EmailField(blank=True)
    lead_time_days = models.PositiveSmallIntegerField(
        "Lead time (days)", default=7, validators=[MinValueValidator(1), MaxValueValidator(180)]
    )
    lead_time_spread_days = models.DecimalField(
        "Lead time spread (days)",
        max_digits=4,
        decimal_places=1,
        default=Decimal("1.0"),
        validators=[MinValueValidator(ZERO)],
        help_text="Standard deviation of the delivery time.",
    )

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(lead_time_days__gte=1), name="supplier_lead_time_positive"
            ),
            models.CheckConstraint(
                condition=Q(lead_time_spread_days__gte=0), name="supplier_spread_not_negative"
            ),
        ]

    def __str__(self) -> str:
        return self.name


class Category(models.Model):
    """A product family."""

    name = models.CharField(max_length=80, unique=True)
    description = models.CharField(max_length=240, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "categories"

    def __str__(self) -> str:
        return self.name


class Product(models.Model):
    """An article that is bought, stored and sold. It carries no quantity: see `StockLevel`."""

    sku = models.CharField("SKU", max_length=24, unique=True, validators=[printable_code])
    barcode = models.CharField(max_length=32, unique=True, validators=[printable_code])
    name = models.CharField(max_length=140)
    description = models.TextField(blank=True)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products")
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="products")
    unit_cost = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(ZERO)]
    )
    sale_price = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(ZERO)]
    )
    lead_time_days = models.PositiveSmallIntegerField(
        "Lead time (days)",
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(180)],
        help_text="Leave empty to use the lead time of the supplier.",
    )
    min_order_qty = models.PositiveIntegerField(
        "Minimum order", default=1, validators=[MinValueValidator(1)]
    )
    pack_size = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
        help_text="Orders are rounded up to full packs.",
    )
    picture = models.SlugField(
        max_length=40, blank=True, help_text="Name of a drawing in the product picture set."
    )
    photo = models.ImageField(
        upload_to="products/",
        blank=True,
        validators=[FileExtensionValidator(["jpg", "jpeg", "png", "webp"])],
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "pk"]
        indexes = [
            models.Index(fields=["name", "id"], name="product_name_idx"),
            models.Index(fields=["category", "name"], name="product_category_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(unit_cost__gte=0), name="product_cost_not_negative"),
            models.CheckConstraint(
                condition=Q(sale_price__gte=0), name="product_price_not_negative"
            ),
            models.CheckConstraint(condition=Q(min_order_qty__gte=1), name="product_moq_positive"),
            models.CheckConstraint(condition=Q(pack_size__gte=1), name="product_pack_positive"),
            models.CheckConstraint(
                condition=Q(lead_time_days__isnull=True) | Q(lead_time_days__gte=1),
                name="product_lead_time_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.sku} {self.name}"

    def get_absolute_url(self) -> str:
        """Address of the product page."""
        return reverse("product_detail", args=[self.pk])

    @property
    def lead_days(self) -> int:
        """Delivery time of this product: its own value, or the one of its supplier."""
        return self.lead_time_days or self.supplier.lead_time_days
