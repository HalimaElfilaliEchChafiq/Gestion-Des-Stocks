"""Overview: what the stock is worth, what is at risk, what happened."""

import hashlib
import time
from collections import Counter
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.db.models import F, Q, Sum
from django.db.models.functions import TruncDate
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from inventory.models import MovementFlag, PurchaseOrder, StockMovement
from inventory.services import analysis
from inventory.web.common import AppRequest, page

ACTIVITY_DAYS = 60
SHOWN_RISKS = 12
SHOWN_LINES = 6
REMEMBERED_SECONDS = 600
LONGEST_WAIT = 10  # seconds
WAIT = 0.05


def class_matrix(rows: list[analysis.ReplenishmentRow]) -> list[dict[str, Any]]:
    """Number of products and value per ABC/XYZ cell, row by row."""
    products = {row.product.pk: row.product for row in rows}
    classes = [p.classification for p in products.values() if getattr(p, "classification", None)]
    counts = Counter((c.abc, c.xyz) for c in classes)
    value = Counter[str]()
    for item in classes:
        value[item.abc] += int(item.yearly_value)
        value[item.abc + item.xyz] += int(item.yearly_value)
    total = sum(value[abc] for abc in "ABC") or 1
    largest = max((value[a + x] for a in "ABC" for x in "XYZ"), default=0) or 1
    return [
        {
            "abc": abc,
            "share": value[abc] / total,
            "cells": [
                {
                    "abc": abc,
                    "xyz": xyz,
                    "count": counts[abc, xyz],
                    "weight": round(value[abc + xyz] / largest * 100),
                }
                for xyz in "XYZ"
            ],
        }
        for abc in "ABC"
    ]


def summary(value: Decimal) -> dict[str, Any]:
    """Figures of the overview, from the advice for every product and warehouse."""
    rows = analysis.replenishment()
    risks = analysis.at_risk(rows)
    to_order = [row for row in rows if row.advice.needs_order]
    daily_cost = sum(
        (Decimal(row.advice.daily_demand) * row.product.unit_cost for row in rows), Decimal(0)
    )
    return {
        "has_forecast": bool(rows),
        "value": value,
        "risks": risks[:SHOWN_RISKS],
        "risk_count": len(risks),
        "empty_count": sum(row.on_hand == 0 and row.advice.stockout_on is not None for row in rows),
        "order_count": len(to_order),
        "order_value": sum((row.value for row in to_order), Decimal(0)),
        "cover_days": value / daily_cost if daily_cost else None,
        "matrix": class_matrix(rows),
    }


def remembered(key: str, compute: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Compute once and share the result between all processes. Others wait for the first one."""
    name = f"overview:{hashlib.sha256(key.encode()).hexdigest()}"
    for _ in range(int(LONGEST_WAIT / WAIT)):
        found: dict[str, Any] | None = cache.get(name)
        if found is not None:
            return found
        if cache.add(f"{name}:busy", 1, LONGEST_WAIT):
            break
        time.sleep(WAIT)
    result = compute()
    cache.set(name, result, REMEMBERED_SECONDS)
    cache.delete(f"{name}:busy")
    return result


@page()
def overview(request: AppRequest) -> HttpResponse:
    """First page after the login."""
    value, key = analysis.fingerprint()
    context = remembered(key, lambda: summary(value)) if key else summary(value)
    return render(request, "dashboard/overview.html", context)


def daily_movements(days: int) -> dict[str, list[Any]]:
    """Pieces received and pieces that left, per day."""
    today = timezone.localdate()
    first = today - timedelta(days=days - 1)
    totals: dict[Any, Any] = {
        row["day"]: row
        for row in StockMovement.objects.filter(occurred_at__date__gte=first)
        .order_by()
        .annotate(day=TruncDate("occurred_at"))
        .values("day")
        .annotate(
            received=Sum("quantity", filter=Q(kind="receipt")),
            left=Sum("quantity", filter=Q(kind__in=StockMovement.DEMAND)),
        )
    }
    dates = [first + timedelta(days=i) for i in range(days)]
    return {
        "days": [d.isoformat() for d in dates],
        "received": [totals.get(d, {}).get("received") or 0 for d in dates],
        "left": [-(totals.get(d, {}).get("left") or 0) for d in dates],
    }


@page()
def activity(request: AppRequest) -> HttpResponse:
    """Second half of the overview, loaded after the first half is on the screen."""
    orders = (
        PurchaseOrder.objects.filter(status__in=PurchaseOrder.OPEN)
        .select_related("supplier", "warehouse")
        .annotate(ordered=Sum("lines__quantity_ordered"), arrived=Sum("lines__quantity_received"))
        .order_by(F("expected_on").asc(nulls_last=True))[:SHOWN_LINES]
    )
    today = timezone.localdate()
    context = {
        "chart": daily_movements(ACTIVITY_DAYS),
        "movements": StockMovement.objects.select_related("product", "warehouse", "recorded_by")[
            :SHOWN_LINES
        ],
        "orders": [(order, order.is_late(today)) for order in orders],
        "flags": MovementFlag.objects.count(),
        "run": (run := analysis.latest_run()),
        "has_forecast": run is not None and run.forecasts.exists(),
    }
    return render(request, "dashboard/_activity.html", context)
