"""Writes the demo world to the database, and removes it again."""

import random
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.utils import timezone

from inventory import ledger_triggers, models
from inventory.demo import catalogue, history
from inventory.services.permissions import Role

MARKER = "demo world created"
PASSWORD = "norda-demo-2026"  # noqa: S105 - public password of a local demonstration
SITES = (("FES", "Fès", "Fès"), ("CAS", "Casablanca", "Casablanca"))
PEOPLE = {
    "nora": ("Nora", "Lind", Role.MANAGER, ()),
    "sam": ("Sam", "Ortiz", Role.OPERATOR, ("FES",)),
    "ines": ("Ines", "Marlow", Role.OPERATOR, ("FES", "CAS")),
    "paul": ("Paul", "Reed", Role.VIEWER, ()),
    "admin": ("Alex", "Haddon", Role.ADMIN, ()),
}
CHUNK = 5000


def is_demo() -> bool:
    """True when the database was filled by this module and by nothing else."""
    return (
        models.AuditEntry.objects.filter(action=MARKER).exists()
        and not User.objects.exclude(username__in=PEOPLE).exists()
    )


def is_empty() -> bool:
    """True when there is nothing to lose."""
    return not User.objects.exists() and not models.Product.objects.exists()


@transaction.atomic
def clear() -> None:
    """Remove the demo world. Refuses to touch anything else."""
    if not is_demo():
        raise CommandError("This database holds real data. The demo reset only removes demo data.")
    ledger_triggers.drop(connection)
    with connection.cursor() as cursor:
        models.MovementFlag.objects.all().delete()
        cursor.execute(f"DELETE FROM {ledger_triggers.TABLE}")  # noqa: S608 - constant
    ledger_triggers.create(connection)
    for model in (
        models.ForecastRun,
        models.PurchaseOrder,
        models.StockLevel,
        models.ImportBatch,
        models.AuditEntry,
        models.Product,
        models.Category,
        models.Supplier,
        models.WarehouseAccess,
        models.Warehouse,
        User,
    ):
        model._default_manager.all().delete()


def _people(sites: dict[str, models.Warehouse]) -> dict[str, User]:
    users = {}
    for username, (first, last, role, access) in PEOPLE.items():
        user = User.objects.create_user(
            username, f"{username}@norda.example", PASSWORD, first_name=first, last_name=last
        )
        user.groups.add(Group.objects.get_or_create(name=role)[0])
        for code in access:
            models.WarehouseAccess.objects.create(user=user, warehouse=sites[code])
        users[username] = user
    return users


def _barcode(number: int) -> str:
    """EAN-13 in the range reserved for use inside a company."""
    digits = f"2000{number:08d}"
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(digits))
    return f"{digits}{-total % 10}"


def _catalogue(items: list[catalogue.Item]) -> list[models.Product]:
    categories = {
        name: models.Category.objects.create(name=name, description=text)
        for name, text in catalogue.CATEGORIES.items()
    }
    suppliers = {
        maker.code: models.Supplier.objects.create(
            code=maker.code,
            name=maker.name,
            email=f"orders@{maker.name.split()[0].lower()}.example",
            lead_time_days=maker.lead_days,
            lead_time_spread_days=Decimal(maker.spread),
        )
        for maker in catalogue.MAKERS
    }
    return models.Product.objects.bulk_create(
        models.Product(
            sku=item.sku,
            barcode=_barcode(1000 + index),
            name=item.name,
            description=item.family.note,
            category=categories[item.family.category],
            supplier=suppliers[item.family.supplier],
            unit_cost=Decimal(str(item.cost)),
            sale_price=(Decimal(str(item.cost)) * Decimal("1.45")).quantize(Decimal("0.1")),
            min_order_qty=item.family.pack,
            pack_size=item.family.pack,
            picture=item.family.picture,
        )
        for index, item in enumerate(items)
    )


@transaction.atomic
def load(until: date, seed: int) -> dict[str, int]:
    """Create the demo world. The last simulated day is `until`."""
    rng = random.Random(seed)  # noqa: S311 - simulation
    sites = {
        code: models.Warehouse.objects.create(code=code, name=name, city=city)
        for code, name, city in SITES
    }
    users = _people(sites)
    items = list(catalogue.items())
    products = _catalogue(items)
    first_day = until - timedelta(days=history.DAYS - 1)
    trade = history.simulate(items, first_day.weekday(), seed)
    site_list = list(sites.values())
    clerk = {0: users["sam"], 1: users["ines"]}

    def at(day: int, opening: int = 8, closing: int = 18) -> datetime:
        moment = time(rng.randrange(opening, closing), rng.randrange(60), rng.randrange(60))
        return timezone.make_aware(datetime.combine(first_day + timedelta(days=day), moment))

    makers = {supplier.code: supplier for supplier in models.Supplier.objects.all()}
    status = models.PurchaseOrder.Status
    orders = models.PurchaseOrder.objects.bulk_create(
        models.PurchaseOrder(
            number=f"PO-{index + 1:05d}",
            supplier=makers[order.supplier],
            warehouse=site_list[order.site],
            status=status.RECEIVED
            if order.closed is not None
            else status.PARTIAL
            if any(received for _, received in order.lines.values())
            else status.SENT,
            created_by=users["nora"],
            sent_at=at(order.sent, 9, 11),
            expected_on=first_day + timedelta(days=order.expected),
            closed_at=at(order.closed) if order.closed is not None else None,
        )
        for index, order in enumerate(trade.orders)
    )
    for order in orders:
        order.created_at = order.sent_at or timezone.now()
    models.PurchaseOrder.objects.bulk_update(orders, ["created_at"], batch_size=500)
    lines = models.PurchaseOrderLine.objects.bulk_create(
        [
            models.PurchaseOrderLine(
                order=orders[index],
                product=products[product],
                quantity_ordered=ordered,
                quantity_received=received,
                unit_cost=products[product].unit_cost,
            )
            for index, order in enumerate(trade.orders)
            for product, (ordered, received) in order.lines.items()
        ],
        batch_size=CHUNK,
    )
    line_of = {(line.order_id, line.product_id): line for line in lines}

    # Times increase inside a day, in the order of the simulation, so running totals stay right.
    moments = sorted(
        ((m.day, at(m.day)) for m in trade.movements), key=lambda pair: (pair[0], pair[1])
    )
    transfers = {pair: _uuid(rng) for pair in {m.pair for m in trade.movements if m.pair}}
    rows = []
    for movement, (_, moment) in zip(trade.movements, moments, strict=True):
        order_row = orders[movement.order] if movement.order is not None else None
        product_row = products[movement.product]
        rows.append(
            models.StockMovement(
                product=product_row,
                warehouse=site_list[movement.site],
                kind=movement.event.kind,
                quantity=movement.quantity,
                balance_after=movement.balance,
                occurred_at=moment,
                recorded_at=moment,
                recorded_by=users["nora"]
                if movement.event in {history.Event.OPENING, history.Event.COUNT}
                else clerk[movement.site],
                reason=movement.event.reason,
                reference=_reference(movement, order_row, rng),
                transfer_id=transfers.get(movement.pair) if movement.pair else None,
                order_line=line_of[order_row.pk, product_row.pk] if order_row else None,
            )
        )
    models.StockMovement.objects.bulk_create(rows, batch_size=CHUNK)
    final = {(m.product, m.site): m.balance for m in trade.movements}
    models.StockLevel.objects.bulk_create(
        models.StockLevel(product=products[p], warehouse=site_list[s], quantity=quantity)
        for (p, s), quantity in final.items()
    )
    models.AuditEntry.objects.create(
        actor=users["admin"], action=MARKER, object_type="database", changes={"seed": seed}
    )
    return {"products": len(products), "movements": len(rows), "purchase orders": len(orders)}


def _uuid(rng: random.Random) -> str:
    return f"{rng.getrandbits(128):032x}"


def _reference(
    movement: history.Movement, order: models.PurchaseOrder | None, rng: random.Random
) -> str:
    if order:
        return order.number
    if movement.event is history.Event.SALE:
        return f"SO-{movement.day:03d}{rng.randrange(1000):03d}"
    return ""
