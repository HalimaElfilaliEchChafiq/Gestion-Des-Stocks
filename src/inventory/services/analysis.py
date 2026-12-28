"""Nightly analysis: demand history, classes, unusual movements, forecasts and reorder advice."""

import logging
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
from django.conf import settings
from django.db import transaction
from django.db.models import F, Q, Subquery, Sum, Value
from django.utils import timezone

from inventory.models import (
    AuditEntry,
    DemandForecast,
    ForecastRun,
    MovementFlag,
    Product,
    ProductClass,
    StockLevel,
    StockMovement,
    Warehouse,
)
from inventory.services import forecasting, planning, purchasing

logger = logging.getLogger(__name__)

HISTORY_DAYS = 550
HORIZON_DAYS = 63
# ABC: products that make 80 % and 95 % of the yearly consumption value.
A_SHARE, B_SHARE = 0.80, 0.95
# XYZ: coefficient of variation of the weekly demand.
X_VARIATION, Y_VARIATION = 0.5, 1.0
CLASS_WEEKS = 26
# A quantity is unusual when it is this many robust deviations away from the typical one.
FLAG_SCORE = 8.0
FLAG_DAYS = 90
FLAG_MIN_MOVEMENTS = 20
LONGEST_RUN = timedelta(minutes=30)
MAD_TO_STD = 1.4826


@dataclass(frozen=True, slots=True)
class ReplenishmentRow:
    """Everything a screen needs to know about one product in one warehouse."""

    product: Product
    warehouse: Warehouse
    on_hand: int
    on_order: int
    forecast: DemandForecast
    advice: planning.Advice

    @property
    def value(self) -> Decimal:
        """Cost of the suggested order."""
        return self.advice.suggested_quantity * self.product.unit_cost

    @property
    def available(self) -> int:
        """Pieces on the shelf and pieces on the way."""
        return self.on_hand + self.on_order

    @property
    def gap_days(self) -> int:
        """Days with an empty shelf, or none, before a delivery ordered today arrives."""
        if self.advice.stockout_on is None:
            return 0
        arrival = timezone.localdate() + timedelta(days=self.product.lead_days)
        return max((arrival - self.advice.stockout_on).days, 0)

    @property
    def reason(self) -> str:
        """Why it is on the list, in a few words."""
        if self.on_hand == 0:
            return "Empty now"
        if self.gap_days:
            days = "1 day" if self.gap_days == 1 else f"{self.gap_days} days"
            return f"Empty {days} before a delivery"
        if self.advice.needs_order:
            return "Reorder point reached"
        return "Reaches the reorder point soon"


def demand_table(until: date) -> pd.DataFrame:
    """Daily demand, one column per (product, warehouse). Days without stock are missing values."""
    first = until - timedelta(days=HISTORY_DAYS - 1)
    keys = ["product", "warehouse"]
    # Older movements only matter as the stock they left behind.
    start = timezone.make_aware(datetime.combine(first, time.min))
    before = (
        pd.DataFrame.from_records(
            StockMovement.objects.filter(occurred_at__lt=start)
            .order_by()
            .values_list("product_id", "warehouse_id")
            .annotate(total=Sum("quantity")),
            columns=[*keys, "total"],
        )
        .set_index(keys)["total"]
        .astype("float64")
    )
    rows = StockMovement.objects.filter(occurred_at__gte=start).order_by()
    table = pd.DataFrame.from_records(
        rows.values_list("product_id", "warehouse_id", "kind", "quantity", "occurred_at").iterator(
            chunk_size=10_000
        ),
        columns=[*keys, "kind", "quantity", "at"],
    )
    if table.empty:
        return pd.DataFrame()
    table["day"] = (
        pd.to_datetime(table["at"], utc=True)
        .dt.tz_convert(timezone.get_current_timezone_name())
        .dt.normalize()
        .dt.tz_localize(None)
    )
    oldest = pd.Timestamp(first) if len(before) else table["day"].min()
    days = pd.date_range(oldest, until, name="day")
    sold = table[table["kind"].isin(StockMovement.DEMAND)]
    demand = (
        (-sold["quantity"]).groupby([sold["day"], sold["product"], sold["warehouse"]]).sum()
    ).unstack(keys)
    change = table.groupby(["day", *keys])["quantity"].sum().unstack(keys)
    columns = change.columns.union(before.index)
    demand = demand.reindex(index=days, columns=columns).fillna(0.0)
    change = change.reindex(index=days, columns=columns).fillna(0.0)
    opening = change.cumsum().shift(1).fillna(0.0) + before.reindex(columns).fillna(0.0)
    return demand.mask((opening <= 0) & (demand == 0)).astype("float64")


def cap_exceptions(demand: pd.DataFrame) -> pd.DataFrame:
    """Limit single extreme days, so that one exceptional sale does not inflate the forecast."""
    selling = demand.where(demand > 0)
    median = selling.median()
    deviation = (selling - median).abs().median() * MAD_TO_STD
    limit = median + FLAG_SCORE * deviation.clip(lower=1.0).combine(median * 0.5, max)
    return demand.clip(upper=limit.fillna(np.inf), axis=1)


def classify(demand: pd.DataFrame, costs: Mapping[int, Decimal]) -> dict[int, ProductClass]:
    """ABC class from the yearly value, XYZ class from the regularity of the weekly demand."""
    per_product = demand.fillna(0.0).T.groupby(level="product").sum().T
    pieces = per_product.tail(365).sum()
    value = pd.Series({pk: pieces.get(pk, 0.0) * float(cost) for pk, cost in costs.items()})
    ranked = value.sort_values(ascending=False)
    total = ranked.sum()
    # The product that crosses the limit still belongs to the better class.
    before = (ranked.cumsum() - ranked) / total if total else ranked * 0 + 1
    recent = per_product.tail(CLASS_WEEKS * forecasting.WEEK).to_numpy()
    weeks = len(recent) // forecasting.WEEK
    weekly = (
        recent[len(recent) - weeks * forecasting.WEEK :]
        .reshape(weeks, forecasting.WEEK, -1)
        .sum(axis=1)
    )
    mean = weekly.mean(axis=0)
    ratio = np.divide(weekly.std(axis=0), mean, out=np.full(len(mean), np.nan), where=mean > 0)
    variation = {int(str(pk)): float(x) for pk, x in zip(per_product.columns, ratio, strict=True)}
    result = {}
    for pk in costs:
        share, cv = before[pk], variation.get(pk, np.nan)
        result[pk] = ProductClass(
            product_id=pk,
            abc="A" if share < A_SHARE else "B" if share < B_SHARE else "C",
            xyz="X" if cv <= X_VARIATION else "Y" if cv <= Y_VARIATION else "Z",
            yearly_value=Decimal(str(round(value[pk], 2))),
            variation=None if np.isnan(cv) else float(cv),
        )
    return result


def find_unusual_movements(today: date) -> list[MovementFlag]:
    """Recent sales and internal uses far above what is typical for the product and place."""
    since = today - timedelta(days=HISTORY_DAYS)
    rows = StockMovement.objects.filter(
        Q(kind__in=StockMovement.DEMAND), occurred_at__date__gte=since
    ).values_list("pk", "product_id", "warehouse_id", "quantity", "occurred_at")
    table = pd.DataFrame.from_records(
        rows.order_by(), columns=["pk", "product", "warehouse", "quantity", "at"]
    )
    if table.empty:
        return []
    table["size"] = table["quantity"].abs()
    groups = table.groupby(["product", "warehouse"])["size"]
    median = groups.transform("median")
    mad = (table["size"] - median).abs().groupby([table["product"], table["warehouse"]])
    deviation = (mad.transform("median") * MAD_TO_STD).clip(lower=1.0)
    table["score"] = (table["size"] - median) / np.maximum(deviation, median * 0.5)
    table["median"] = median
    recent = pd.to_datetime(table["at"], utc=True) >= pd.Timestamp(
        today - timedelta(days=FLAG_DAYS), tz="UTC"
    )
    enough = groups.transform("size") >= FLAG_MIN_MOVEMENTS
    found = table[recent & enough & (table["score"] >= FLAG_SCORE)]
    return [
        MovementFlag(movement_id=int(pk), score=float(score), typical_quantity=int(typical))
        for pk, score, typical in found[["pk", "score", "median"]].to_numpy().tolist()
    ]


def run() -> ForecastRun:
    """Execute the whole analysis and store the result."""
    today = timezone.localdate()
    until = today - timedelta(days=1)
    # Only one analysis runs at a time: an unfinished one was interrupted with its worker.
    ForecastRun.objects.filter(status=ForecastRun.Status.RUNNING).update(
        status=ForecastRun.Status.FAILED, message="Interrupted", finished_at=timezone.now()
    )
    record = ForecastRun.objects.create(
        history_until=until, horizon_days=HORIZON_DAYS, model=settings.FORECAST_MODEL
    )
    try:
        _run(record, until)
    except Exception as error:
        logger.exception("analysis failed")
        record.status = ForecastRun.Status.FAILED
        record.message = str(error)[:240]
        record.finished_at = timezone.now()
        record.save()
        raise
    return record


def _run(record: ForecastRun, until: date) -> None:
    demand = demand_table(until)
    if len(demand) < forecasting.MIN_HISTORY_DAYS:
        raise ValueError(
            f"{len(demand)} days of history; at least {forecasting.MIN_HISTORY_DAYS} are needed."
        )
    result = forecasting.forecast(
        cap_exceptions(demand),
        HORIZON_DAYS,
        settings.FORECAST_MODEL,
        processes=settings.FORECAST_PROCESSES,
    )
    costs = dict(Product.objects.values_list("pk", "unit_cost"))
    classes = classify(demand, costs)
    flags = find_unusual_movements(until)
    pairs = np.array(demand.columns.to_list(), dtype=int).reshape(-1, 2).tolist()
    forecasts = [
        DemandForecast(
            run=record,
            product_id=product,
            warehouse_id=warehouse,
            mae=float(result.mae[i]),
            naive_mae=float(result.naive_mae[i]),
            error_std=float(result.error_std[i]),
            mean=np.round(result.mean[i], 3).tolist(),
            low=np.round(result.low[i], 3).tolist(),
            high=np.round(result.high[i], 3).tolist(),
        )
        for i, (product, warehouse) in enumerate(pairs)
    ]
    compared = result.naive_mae > 0
    with transaction.atomic():
        DemandForecast.objects.bulk_create(forecasts, batch_size=500)
        ProductClass.objects.all().delete()
        ProductClass.objects.bulk_create(classes.values())
        MovementFlag.objects.all().delete()
        MovementFlag.objects.bulk_create(flags)
        record.status = ForecastRun.Status.DONE
        record.finished_at = timezone.now()
        record.series_count = len(forecasts)
        record.beats_naive_share = (
            float((result.mae[compared] < result.naive_mae[compared]).mean())
            if compared.any()
            else None
        )
        record.save()
        # Forecasts of earlier runs take space and are never shown.
        ForecastRun.objects.exclude(pk=record.pk).filter(started_at__lt=record.started_at).delete()
    logger.info("analysis done", extra={"series": len(forecasts), "flags": len(flags)})


def is_running() -> bool:
    """True while the worker computes. A run that takes far too long was interrupted."""
    return ForecastRun.objects.filter(
        status=ForecastRun.Status.RUNNING, started_at__gte=timezone.now() - LONGEST_RUN
    ).exists()


def latest_run() -> ForecastRun | None:
    """Last complete analysis."""
    return ForecastRun.objects.filter(status=ForecastRun.Status.DONE).first()


def upcoming(forecast: DemandForecast, run_until: date, today: date) -> slice:
    """Part of the stored arrays that starts today, even when the analysis is a few days old."""
    offset = max((today - run_until).days - 1, 0)
    return slice(min(offset, len(forecast.mean) - forecasting.WEEK), None)


def replenishment(
    *,
    warehouse: Warehouse | None = None,
    products: Collection[int] | None = None,
    policy: planning.Policy | None = None,
) -> list[ReplenishmentRow]:
    """Reorder advice for the current stock, most urgent first."""
    today = timezone.localdate()
    # A new run replaces the previous one in one transaction, so only one is complete.
    forecasts = DemandForecast.objects.filter(
        run__status=ForecastRun.Status.DONE, product__is_active=True, warehouse__is_active=True
    )
    if products is None:
        # The band is only drawn on the page of one product, and reading it takes time.
        forecasts = forecasts.defer("low", "high")
    levels = StockLevel.objects.all()
    if warehouse:
        forecasts, levels = (
            forecasts.filter(warehouse=warehouse),
            levels.filter(warehouse=warehouse),
        )
    if products is not None:
        forecasts = forecasts.filter(product__in=products)
        levels = levels.filter(product__in=products)
    on_hand = {
        (row["product_id"], row["warehouse_id"]): row["quantity"]
        for row in levels.order_by().values("product_id", "warehouse_id", "quantity")
    }
    on_order = purchasing.open_quantities()
    rows = []
    for item in forecasts.select_related(
        "run", "product__supplier", "product__category", "product__classification", "warehouse"
    ):
        key = (item.product_id, item.warehouse_id)
        goods = item.product
        position = planning.Position(
            on_hand=on_hand.get(key, 0),
            on_order=on_order.get(key, 0),
            lead_days=goods.lead_days,
            lead_spread_days=float(goods.supplier.lead_time_spread_days),
            unit_cost=float(goods.unit_cost),
            min_order_qty=goods.min_order_qty,
            pack_size=goods.pack_size,
        )
        window = upcoming(item, item.run.history_until, today)
        advice = planning.advise(position, item.mean[window], item.error_std, today, policy)
        rows.append(
            ReplenishmentRow(
                goods, item.warehouse, position.on_hand, position.on_order, item, advice
            )
        )
    return sorted(rows, key=_priority)


URGENCY_ORDER = {urgency: index for index, urgency in enumerate(planning.Urgency)}


def _priority(row: ReplenishmentRow) -> tuple[int, date, Decimal]:
    return (
        URGENCY_ORDER[row.advice.urgency],
        row.advice.stockout_on or date.max,
        -row.value,
    )


def at_risk(rows: Iterable[ReplenishmentRow]) -> list[ReplenishmentRow]:
    """Products that are empty, or will be before a delivery ordered today could arrive."""
    today = timezone.localdate()
    return [
        row
        for row in rows
        if row.advice.stockout_on
        and row.advice.stockout_on <= today + timedelta(days=row.product.lead_days)
    ]


def fingerprint() -> tuple[Decimal, str | None]:
    """Value of the stock, and a text that changes with everything the advice depends on.

    Movements change the newest ledger line; orders, products, suppliers and warehouses leave an
    audit entry. Without a finished analysis there is nothing to remember, and the text is None.
    """

    def newest(model: type[StockMovement] | type[AuditEntry]) -> Subquery:
        return Subquery(model.objects.order_by("-pk").values("pk")[:1])

    worth = (
        StockLevel.objects.order_by()
        .annotate(everything=Value(1))
        .values("everything")
        .annotate(value=Sum(F("quantity") * F("product__unit_cost")))
        .values("value")
    )
    run = (
        ForecastRun.objects.filter(status=ForecastRun.Status.DONE)
        .annotate(movement=newest(StockMovement), entry=newest(AuditEntry), value=Subquery(worth))
        .first()
    )
    if run is None:
        return inventory_value(), None
    parts = (run.pk, run.started_at.isoformat(), run.movement, run.entry, timezone.localdate())
    return (run.value or Decimal(0)).quantize(Decimal("0.01")), "|".join(map(str, parts))


def inventory_value(warehouse: Warehouse | None = None) -> Decimal:
    """Cost of everything on the shelves."""
    levels = StockLevel.objects.filter(warehouse=warehouse) if warehouse else StockLevel.objects
    values = levels.annotate(value=F("quantity") * F("product__unit_cost")).values_list(
        "value", flat=True
    )
    # SQLite returns more decimals than money has.
    return sum(values, Decimal(0)).quantize(Decimal("0.01"))
