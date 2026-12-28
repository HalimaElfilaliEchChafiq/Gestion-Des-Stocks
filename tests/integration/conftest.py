"""A small company with forecasts, without running the models."""

from datetime import timedelta
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.utils import timezone

from inventory.models import (
    DemandForecast,
    ForecastRun,
    MovementFlag,
    Product,
    ProductClass,
    StockMovement,
    Warehouse,
)
from inventory.services import analysis


@pytest.fixture
def planned(stocked: Product, fes: Warehouse, manager: User) -> Product:
    """10 pieces in Fès, 2 sold per day, 9 days of delivery: it must be ordered today."""
    until = timezone.localdate() - timedelta(days=1)
    run = ForecastRun.objects.create(
        status=ForecastRun.Status.DONE,
        history_until=until,
        horizon_days=analysis.HORIZON_DAYS,
        model="blend",
        finished_at=timezone.now(),
    )
    days = analysis.HORIZON_DAYS
    DemandForecast.objects.create(
        run=run, product=stocked, warehouse=fes, mae=2.0, naive_mae=4.0, error_std=1.0,
        mean=[2.0] * days, low=[1.0] * days, high=[3.0] * days,
    )  # fmt: skip
    ProductClass.objects.create(product=stocked, abc="A", xyz="X", yearly_value=9125, variation=0.2)
    movement: Any = StockMovement.objects.first()
    MovementFlag.objects.create(movement=movement, score=7.0, typical_quantity=2)
    return stocked
