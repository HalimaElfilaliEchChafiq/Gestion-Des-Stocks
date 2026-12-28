"""Fill a database with 10,000 products for the load test.

    python manage.py seed_demo && python -m tests.perf.large_catalogue 10000

Copies of the demo products get their own names, codes, stock, classes and forecasts. Never run it
on a database that you want to keep.
"""

import copy
import sys
from collections import defaultdict
from typing import Any

import django

BATCH = 2000


def main(target: int) -> None:
    from django.db import connection, transaction
    from django.utils import timezone

    from inventory.models import (
        DemandForecast,
        Product,
        ProductClass,
        StockLevel,
        StockMovement,
    )
    from inventory.services import stock

    originals = list(Product.objects.order_by("pk")[:149])
    children: dict[type[Any], dict[int, list[Any]]] = {}
    for model in (StockLevel, ProductClass, DemandForecast):
        children[model] = defaultdict(list)
        for row in model.objects.filter(product__in=originals):
            children[model][row.product_id].append(row)
    user_id = StockMovement.objects.values_list("recorded_by_id", flat=True).first()
    with transaction.atomic():
        copies = []
        for number in range(target - Product.objects.count()):
            product = copy.copy(originals[number % len(originals)])
            product.pk, product._state.adding = None, True
            series = number // len(originals) + 2
            product.sku = f"{product.sku}-{series}"
            product.name = f"{product.name}, series {series}"
            product.barcode = f"29{number:011d}"
            copies.append(product)
        Product.objects.bulk_create(copies, batch_size=BATCH)
        movements: list[StockMovement] = []
        for model, rows in children.items():
            clones = []
            for number, product in enumerate(copies):
                for row in rows[originals[number % len(originals)].pk]:
                    clone = copy.copy(row)
                    clone.pk, clone._state.adding = None, True
                    clone.product_id = product.pk
                    clones.append(clone)
                    if model is StockLevel and clone.quantity:
                        movements.append(
                            StockMovement(
                                product_id=product.pk,
                                warehouse_id=clone.warehouse_id,
                                kind=StockMovement.Kind.RECEIPT,
                                quantity=clone.quantity,
                                balance_after=clone.quantity,
                                occurred_at=timezone.now(),
                                recorded_by_id=user_id,
                                reason="Opening stock",
                            )
                        )
            model.objects.bulk_create(clones, batch_size=BATCH)
        StockMovement.objects.bulk_create(movements, batch_size=BATCH)
    if stock.verify_ledger():
        raise SystemExit("Stock levels differ from the ledger.")
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE")
    print(f"{Product.objects.count():,} products, {StockMovement.objects.count():,} movements")


if __name__ == "__main__":
    django.setup()
    main(int(sys.argv[1]))
