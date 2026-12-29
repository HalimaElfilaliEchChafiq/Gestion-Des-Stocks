"""Product classes, forecast quality and unusual movements."""

import math
from typing import Any

from django.contrib import messages
from django.db.models import Count, Sum
from django.http import HttpResponse
from django.shortcuts import redirect, render

from inventory import tasks
from inventory.models import DemandForecast, ForecastRun, MovementFlag, Product, ProductClass
from inventory.services import analysis
from inventory.services.permissions import Action
from inventory.web.common import AppRequest, page, paginate

MATERIAL_ERROR = 0.5  # pieces
ADVICE = {
    "AX": "Valuable and regular. Order often, in small quantities.",
    "AY": "Valuable, variable demand. Check the forecast before each order.",
    "AZ": "Valuable and irregular. Decide these orders one by one.",
    "BX": "Regular, medium value. Follow the suggested orders.",
    "BY": "Medium value, variable demand. Follow the suggestions, review monthly.",
    "BZ": "Medium value, irregular. Keep a moderate safety stock.",
    "CX": "Low value, regular. Order rarely, in large quantities.",
    "CY": "Low value. A larger stock costs little.",
    "CZ": "Low value and irregular. Ask whether to keep these products.",
}

# Range of 1 - error / error of the simple method, from best to worst.
GAIN_RANGES = (
    ("More than half smaller", 0.5, math.inf),
    ("A quarter to a half smaller", 0.25, 0.5),
    ("Up to a quarter smaller", 0.0, 0.25),
    ("Up to a quarter larger", -0.25, 0.0),
    ("More than a quarter larger", -math.inf, -0.25),
)


@page()
def classes(request: AppRequest) -> HttpResponse:
    """ABC/XYZ matrix with the products of one cell."""
    chosen = request.GET.get("class", "AX").upper()
    if chosen not in ADVICE:
        chosen = "AX"
    totals = {
        row["abc"] + row["xyz"]: row
        for row in ProductClass.objects.values("abc", "xyz")
        .order_by()
        .annotate(count=Count("pk"), value=Sum("yearly_value"))
    }
    everything = float(sum(row["value"] for row in totals.values())) or 1.0
    largest = max((float(row["value"]) for row in totals.values()), default=1.0) or 1.0
    matrix: list[dict[str, Any]] = []
    for abc in "ABC":
        cells = []
        for xyz in "XYZ":
            row = totals.get(abc + xyz)
            value = float(row["value"]) if row else 0.0
            cells.append(
                {
                    "name": abc + xyz,
                    "count": row["count"] if row else 0,
                    "share": value / everything,
                    "weight": round(100 * value / largest),
                    "advice": ADVICE[abc + xyz],
                }
            )
        matrix.append({"abc": abc, "cells": cells})
    products = (
        Product.objects.filter(classification__abc=chosen[0], classification__xyz=chosen[1])
        .select_related("classification", "category")
        .annotate(stock_total=Sum("levels__quantity"))
        .order_by("-classification__yearly_value")
    )
    context = {
        "matrix": matrix,
        "chosen": chosen,
        "advice": ADVICE[chosen],
        "results": paginate(request, products, 50),
        "run": ForecastRun.objects.first(),
        "tab": "classes",
    }
    return render(request, "insights/classes.html", context)


def _spread(gains: list[float]) -> list[dict[str, Any]]:
    """How many forecasts fall in each range of gain, best first."""
    counts = [
        (label, sum(low <= gain < high for gain in gains)) for label, low, high in GAIN_RANGES
    ]
    largest = max((count for _, count in counts), default=0) or 1
    return [
        {"label": label, "count": count, "width": round(100 * count / largest)}
        for label, count in counts
    ]


@page()
def forecasts(request: AppRequest) -> HttpResponse:
    """How wrong the forecasts were on the last weeks, product by product."""
    run = analysis.latest_run()
    items = (
        DemandForecast.objects.filter(run=run)
        .select_related("product", "warehouse")
        .defer("low", "high")
        .order_by("product__name", "warehouse__name")
    )
    rows = [
        {
            "item": item,
            "weekly": sum(item.mean[:28]) / 4,
            "gain": 1 - item.mae / item.naive_mae if item.naive_mae else None,
            "is_worse": item.mae - item.naive_mae >= MATERIAL_ERROR,
        }
        for item in items
    ]
    # Counted in pieces: twice an error of almost nothing is still almost nothing.
    rows.sort(key=lambda row: row["item"].naive_mae - row["item"].mae)
    compared = [row["gain"] for row in rows if row["gain"] is not None]
    context = {
        "results": paginate(request, rows, 50),
        "run": run,
        "better": sum(gain > 0 for gain in compared),
        "compared": len(compared),
        "spread": _spread(compared),
        "tab": "forecasts",
    }
    return render(request, "insights/forecasts.html", context)


@page()
def unusual(request: AppRequest) -> HttpResponse:
    """Movements far above the typical quantity."""
    flags = MovementFlag.objects.select_related(
        "movement__product", "movement__warehouse", "movement__recorded_by"
    ).order_by("-movement__occurred_at")
    context = {
        "results": paginate(request, flags),
        "days": analysis.FLAG_DAYS,
        "tab": "unusual",
        "run": ForecastRun.objects.first(),
    }
    return render(request, "insights/unusual.html", context)


@page(Action.MANAGE_ORDERS)
def refresh(request: AppRequest) -> HttpResponse:
    """Ask the worker for a new analysis."""
    if request.method == "POST":
        running = analysis.is_running()
        if running:
            messages.info(request, "An analysis is already running.")
        else:
            tasks.refresh_analysis()
            messages.success(request, "The worker computes new forecasts. It takes about a minute.")
    return redirect("insights_forecasts")
