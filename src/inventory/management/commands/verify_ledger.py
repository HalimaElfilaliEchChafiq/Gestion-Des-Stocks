"""Check that stock levels equal the ledger."""

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from inventory.models import StockMovement
from inventory.services import stock


class Command(BaseCommand):
    """Compare every stock level with the sum of its movements."""

    help = "Check that every stock level equals the sum of its movements."

    def handle(self, *args: Any, **options: Any) -> None:
        """Print the differences and fail when there is one."""
        differences = stock.verify_ledger()
        for item in differences:
            self.stderr.write(
                f"product {item.product_id}, warehouse {item.warehouse_id}: "
                f"level {item.level}, ledger {item.ledger}"
            )
        if differences:
            raise CommandError(f"{len(differences)} stock levels differ from the ledger.")
        self.stdout.write(f"{StockMovement.objects.count():,} movements, no difference.")
