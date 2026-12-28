"""The demo company: offline, repeatable, and with a ledger that adds up."""

import socket
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.db import transaction
from django.db.models import Count, Sum

from inventory.demo import history, loader
from inventory.models import (
    DemandForecast,
    Product,
    ProductClass,
    PurchaseOrder,
    StockLevel,
    StockMovement,
)
from inventory.services import analysis, stock

pytestmark = [pytest.mark.slow, pytest.mark.django_db]


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("The demo must work without a network.")

    monkeypatch.setattr(socket.socket, "connect", refuse)


def test_the_demo_company(offline: None) -> None:
    call_command("seed_demo", "--no-forecast")
    assert 140 <= Product.objects.count() <= 160
    assert Product.objects.values("category").distinct().count() >= 6
    assert StockMovement.objects.count() > 50_000
    assert not StockLevel.objects.filter(quantity__lt=0).exists()
    assert stock.verify_ledger() == []
    kinds = set(StockMovement.objects.order_by().values_list("kind", flat=True).distinct())
    assert kinds == set(StockMovement.Kind.values)
    # Both sides of every transfer exist and cancel each other.
    pairs = (
        StockMovement.objects.exclude(transfer_id=None)
        .order_by()
        .values("transfer_id")
        .annotate(lines=Count("pk"), total=Sum("quantity"))
    )
    assert all(pair["lines"] == 2 and pair["total"] == 0 for pair in pairs)
    assert PurchaseOrder.objects.filter(status__in=PurchaseOrder.OPEN).exists()
    # A second start of the containers must not touch the data.
    call_command("seed_demo", "--if-empty")
    with pytest.raises(CommandError, match="not empty"):
        call_command("seed_demo")
    User.objects.create_user("real.person", password="a-long-pass-1")
    with pytest.raises(CommandError, match="real data"):
        call_command("seed_demo", "--reset")
    User.objects.get(username="real.person").delete()
    last_day = StockMovement.objects.latest("occurred_at").occurred_at.date()
    assert len(analysis.demand_table(last_day)) == min(analysis.HISTORY_DAYS, history.DAYS)
    with transaction.atomic():
        loader.clear()
    assert loader.is_empty()


def test_the_same_seed_gives_the_same_history() -> None:
    items = list(loader.catalogue.items())
    one, two, other = (history.simulate(items, 0, seed) for seed in (7, 7, 8))
    assert one.movements == two.movements
    assert one.movements != other.movements


def test_the_whole_analysis_on_a_small_company(monkeypatch: pytest.MonkeyPatch) -> None:
    everything = list(loader.catalogue.items())
    monkeypatch.setattr(loader.catalogue, "items", lambda: everything[::12])
    call_command("seed_demo")
    run = analysis.latest_run()
    assert run is not None
    assert run.series_count == DemandForecast.objects.count() > 10
    assert ProductClass.objects.count() == Product.objects.count()
    rows = analysis.replenishment()
    assert len(rows) == run.series_count
    order = [analysis.URGENCY_ORDER[row.advice.urgency] for row in rows]
    assert order == sorted(order)
    assert all(row.advice.stockout_on for row in analysis.at_risk(rows))
    call_command("verify_ledger")
