"""Fill an empty database with the demo company. Works offline."""

from datetime import date, timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.utils import timezone

from inventory.demo import loader
from inventory.services import analysis, stock


class Command(BaseCommand):
    """Create Norda Supply: products, people and 18 months of movements."""

    help = "Create the demo company with 18 months of movements. No internet connection needed."

    def add_arguments(self, parser: CommandParser) -> None:
        """Options."""
        parser.add_argument("--reset", action="store_true", help="remove the demo data first")
        parser.add_argument("--if-empty", action="store_true", help="do nothing when data exists")
        parser.add_argument("--no-forecast", action="store_true", help="skip the first analysis")
        parser.add_argument("--seed", type=int, default=7)
        parser.add_argument("--until", type=date.fromisoformat, help="last simulated day")

    def handle(self, *args: Any, **options: Any) -> None:
        """Load the data, check the ledger, run the first analysis."""
        with transaction.atomic():
            if not loader.is_empty():
                if options["if_empty"]:
                    self.stdout.write("The database already holds data: nothing to do.")
                    return
                if not options["reset"]:
                    raise CommandError("The database is not empty. Add --reset to start again.")
                loader.clear()
            until = options["until"] or timezone.localdate() - timedelta(days=1)
            for label, number in loader.load(until, options["seed"]).items():
                self.stdout.write(f"{number:>7,} {label}")
            if stock.verify_ledger():
                raise CommandError("Stock levels differ from the ledger.")
            self.stdout.write("Every stock level equals the sum of its movements.")
        if not options["no_forecast"]:
            self.stdout.write("Computing the first forecasts, about one minute...")
            run = analysis.run()
            self.stdout.write(f"{run.series_count:>7,} forecasts")
        self.stdout.write(self.style.SUCCESS("Demo company ready."))
