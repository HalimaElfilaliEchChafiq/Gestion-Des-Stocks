"""Application configuration."""

from django.apps import AppConfig


class InventoryConfig(AppConfig):
    """Stock ledger, analytics, replenishment and assistant."""

    name = "inventory"
    verbose_name = "Inventory"

    def ready(self) -> None:
        """Connect signal handlers."""
        from inventory import signals  # noqa: F401, PLC0415
