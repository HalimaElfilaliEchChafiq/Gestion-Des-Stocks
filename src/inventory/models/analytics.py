"""Results of the background analysis."""

from django.db import models

from .catalogue import Product, Warehouse
from .stock import StockMovement


class ForecastRun(models.Model):
    """One execution of the nightly analysis."""

    class Status(models.TextChoices):
        """State of the run."""

        RUNNING = "running", "Running"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"

    status = models.CharField(max_length=8, choices=Status.choices, default=Status.RUNNING)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    history_until = models.DateField()
    horizon_days = models.PositiveSmallIntegerField()
    model = models.CharField(max_length=40)
    series_count = models.PositiveIntegerField(default=0)
    beats_naive_share = models.FloatField(null=True, blank=True)
    message = models.CharField(max_length=240, blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self) -> str:
        return f"{self.started_at:%Y-%m-%d %H:%M} {self.status}"


class DemandForecast(models.Model):
    """Daily demand forecast of one product in one warehouse."""

    run = models.ForeignKey(ForecastRun, on_delete=models.CASCADE, related_name="forecasts")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="forecasts")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.CASCADE, related_name="forecasts")
    mae = models.FloatField(help_text="Backtest mean absolute error of a weekly total.")
    naive_mae = models.FloatField(help_text="Same error for the seasonal-naive guess.")
    error_std = models.FloatField(help_text="Backtest error per day.")
    mean = models.JSONField(help_text="Expected pieces per day, starting the day after the run.")
    low = models.JSONField()
    high = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["run", "product", "warehouse"], name="one_forecast_per_run"
            )
        ]

    def __str__(self) -> str:
        return f"{self.product_id} @ {self.warehouse_id}"


class ProductClass(models.Model):
    """ABC (value) and XYZ (regularity) class of a product."""

    product = models.OneToOneField(Product, on_delete=models.CASCADE, related_name="classification")
    abc = models.CharField(max_length=1)
    xyz = models.CharField(max_length=1)
    yearly_value = models.DecimalField(max_digits=14, decimal_places=2)
    variation = models.FloatField(null=True, help_text="Coefficient of variation, weekly demand.")

    class Meta:
        indexes = [models.Index(fields=["abc", "xyz"], name="class_idx")]

    def __str__(self) -> str:
        return f"{self.abc}{self.xyz}"


class MovementFlag(models.Model):
    """A movement whose quantity is unusual for its product."""

    movement = models.OneToOneField(StockMovement, on_delete=models.CASCADE, related_name="flag")
    score = models.FloatField()
    typical_quantity = models.PositiveIntegerField()

    def __str__(self) -> str:
        return f"{self.movement_id}: {self.score:.1f}"

    @property
    def times_usual(self) -> float:
        """How many usual quantities fit into this one."""
        return abs(self.movement.quantity) / max(self.typical_quantity, 1)
