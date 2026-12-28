"""Day-by-day replay of ordering decisions on the public sales data.

Each evening a policy sees the stock on hand, the open orders and the past, and decides what to
order. Deliveries take a random number of days and sometimes arrive in two parts. Demand that finds
an empty shelf is lost. Every policy meets the same demand, the same delivery times and uses the
same order-size formula; they differ only in how they set the reorder point.

Policies
fixed      one reorder level per product, set from the development year and kept all year
moving     reorder level recalculated every week from the average of the last 28 days
stockpilot reorder level from the current forecast, its measured error and a service level balanced
           by cost, exactly as in `inventory.services.planning`

The strictness of a policy is one number. For the classic policies it is the usual safety factor,
the same for all products. For the balanced ones it is the cost of a stock-out.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.special import ndtr, ndtri

from evaluation.backtest import HORIZON
from inventory.services.forecasting import WEEK, Floats
from inventory.services.planning import MAX_SERVICE_LEVEL, MIN_SERVICE_LEVEL

MIN_LEAD, MAX_LEAD = 4, 15
LEAD_SPREAD = 0.25
PARTIAL_SHARE = 0.15
ORDER_COST = 5.0
YEARLY_HOLDING_RATE = 0.25
REVIEW_DAYS = 1
LONGEST = 90


@dataclass(frozen=True, slots=True)
class World:
    """Everything the simulation needs. Quantities are (days, products)."""

    demand: Floats
    start: int
    origins: Sequence[int]
    price: Floats
    lead: Floats
    reference: Floats  # development-year demand, used by the fixed policy

    @property
    def days(self) -> int:
        """Length of the replay."""
        return len(self.demand) - self.start


@dataclass(frozen=True, slots=True)
class Levels:
    """Reorder point and order-up-to level for every day, shape (days, products)."""

    reorder: Floats
    target: Floats


@dataclass(slots=True)
class Outcome:
    """Results per seed and product, shape (seeds, products)."""

    empty: Floats
    lost: Floats
    wanted: Floats
    value: Floats
    orders: Floats = field(default_factory=lambda: np.zeros(0))

    @property
    def empty_share(self) -> float:
        """Share of product-days that end with an empty shelf."""
        return float(self.empty.mean())

    @property
    def fill_rate(self) -> float:
        """Share of the wanted pieces that were delivered."""
        return float(1 - self.lost.sum() / self.wanted.sum())

    @property
    def stock_value(self) -> float:
        """Average value of the whole stock."""
        return float(self.value.sum(axis=1).mean())


def lead_times(products: int, seed: int = 11) -> Floats:
    """Usual delivery time of every product. The dataset has none, so they are drawn once."""
    return np.random.default_rng(seed).integers(MIN_LEAD, MAX_LEAD, products).astype("float64")


def order_quantity(daily: Floats, price: Floats) -> Floats:
    """Economic order quantity, at least one week of demand."""
    yearly = np.maximum(daily, 0) * 365
    eoq = np.sqrt(2 * yearly * ORDER_COST / (price * YEARLY_HOLDING_RATE))
    return np.asarray(np.maximum(np.ceil(eoq), np.ceil(daily * WEEK)), dtype="float64")


def _deviation(lead: Floats, sigma: Floats, daily: Floats) -> Floats:
    """Spread of the demand during a delivery: same formula as `planning.safety_stock`."""
    return np.asarray(np.sqrt(lead * sigma**2 + (daily * lead * LEAD_SPREAD) ** 2))


def _weekly_sigma(history: Floats) -> Floats:
    """Daily spread derived from weekly totals, shape (products,)."""
    weeks = len(history) // WEEK
    totals = history[-weeks * WEEK :].reshape(weeks, WEEK, -1).sum(axis=1)
    return np.asarray(totals.std(axis=0, ddof=1) / np.sqrt(WEEK))


Safety = Callable[[Floats, Floats, Floats], Floats]


def same_factor(factor: float) -> Safety:
    """The same safety factor for every product."""
    return lambda daily, quantity, spread: np.full_like(daily, factor)


def balanced(stockout_cost: float, price: Floats) -> Safety:
    """Vector form of `planning.balanced_service_level`, as a safety factor."""

    def factor(daily: Floats, quantity: Floats, spread: Floats) -> Floats:
        denominator = (
            np.sqrt(2 * np.pi) * np.maximum(quantity, 1) * price * YEARLY_HOLDING_RATE * spread
        )
        ratio = np.divide(
            np.maximum(daily, 0) * 365 * stockout_cost,
            denominator,
            out=np.zeros_like(daily),
            where=denominator > 0,
        )
        k = np.sqrt(2 * np.log(np.maximum(ratio, 1)))
        return np.asarray(ndtri(np.clip(ndtr(k), MIN_SERVICE_LEVEL, MAX_SERVICE_LEVEL)))

    return factor


def fixed_levels(world: World, safety: Safety) -> Levels:
    """Fixed level: mean demand during the delivery plus the safety stock."""
    lead = world.lead + REVIEW_DAYS
    daily = world.reference.mean(axis=0)
    spread = _deviation(lead, _weekly_sigma(world.reference), daily)
    quantity = order_quantity(daily, world.price)
    reorder = np.ceil(np.maximum(lead * daily + safety(daily, quantity, spread) * spread, 0))
    target = reorder + quantity
    shape = (world.days, len(daily))
    return Levels(np.broadcast_to(reorder, shape), np.broadcast_to(target, shape))


def moving_levels(world: World, safety: Safety) -> Levels:
    """Level from the average and spread of the recent past, refreshed every week."""
    lead = world.lead + REVIEW_DAYS
    reorder = np.empty((world.days, world.demand.shape[1]))
    target = np.empty_like(reorder)
    for origin, first, last in _periods(world):
        daily = world.demand[origin - 28 : origin].mean(axis=0)
        sigma = _weekly_sigma(world.demand[origin - 84 : origin])
        spread, quantity = _deviation(lead, sigma, daily), order_quantity(daily, world.price)
        level = np.ceil(np.maximum(lead * daily + safety(daily, quantity, spread) * spread, 0))
        reorder[first:last] = level
        target[first:last] = level + quantity
    return Levels(reorder, target)


def forecast_levels(world: World, forecast: Floats, sigma: Floats, safety: Safety) -> Levels:
    """StockPilot: demand during the delivery read from the forecast, spread from its past errors.

    `forecast` is (origin, product, horizon) and `sigma` (origin, product), aligned with origins.
    """
    lead = world.lead + REVIEW_DAYS
    products = np.arange(forecast.shape[1])
    cumulative = np.concatenate(
        [np.zeros((*forecast.shape[:2], 1)), np.cumsum(forecast, axis=2)], axis=2
    )
    reorder = np.empty((world.days, forecast.shape[1]))
    target = np.empty_like(reorder)
    position = {origin: i for i, origin in enumerate(world.origins)}
    for origin, first, last in _periods(world):
        i = position[origin]
        daily = forecast[i].mean(axis=1)
        quantity = order_quantity(daily, world.price)
        for day in range(first, last):
            known = world.start + day + 1 - origin
            end = np.minimum(known + lead, HORIZON).astype(int)
            expected = (cumulative[i, products, end] - cumulative[i, :, known]) * (
                lead / (end - known)
            )
            spread = _deviation(lead, sigma[i], expected / lead)
            level = np.ceil(np.maximum(expected + safety(daily, quantity, spread) * spread, 0))
            reorder[day] = level
            target[day] = level + quantity
    return Levels(reorder, target)


def _periods(world: World) -> list[tuple[int, int, int]]:
    """(origin, first day, day after the last) of every forecast used in the replay.

    The decision of day d is taken in the evening, when d + 1 days are known.
    """
    used = [o for o in world.origins if o < world.start + world.days + 1]
    result = []
    for index, origin in enumerate(used):
        first = max(origin - world.start - 1, 0)
        following = used[index + 1] if index + 1 < len(used) else world.start + world.days + 1
        last = min(following - world.start - 1, world.days)
        if last > first:
            result.append((origin, first, last))
    return result


def simulate(world: World, levels: Levels, seeds: int = 20, warmup: int = 0) -> Outcome:
    """Replay the period for several draws of the delivery times."""
    products = world.demand.shape[1]
    rng = np.random.default_rng(2026)
    shape = (world.days, seeds, products)
    # Drawn in advance for every day, so that all policies meet the same delivery times.
    spread = rng.gamma(1 / LEAD_SPREAD**2, LEAD_SPREAD**2, shape)
    delays = np.clip(np.rint(world.lead * spread), 1, LONGEST).astype(int)
    split = np.where(rng.random(shape) < PARTIAL_SHARE, rng.uniform(0.5, 0.9, shape), 1.0)
    extra = np.clip(np.rint(world.lead * 0.5 * rng.uniform(0.5, 1.5, shape)), 1, LONGEST).astype(
        int
    )

    arrivals = np.zeros((world.days + 2 * LONGEST + 2, seeds, products))
    on_hand = np.broadcast_to(levels.target[0], (seeds, products)).copy()
    on_order = np.zeros((seeds, products))
    seed_index, product_index = np.indices((seeds, products))
    empty, lost, wanted, value, orders = (np.zeros((seeds, products)) for _ in range(5))
    for day in range(world.days):
        on_hand += arrivals[day]
        on_order -= arrivals[day]
        demand = world.demand[world.start + day]
        sold = np.minimum(on_hand, demand)
        on_hand -= sold
        if day >= warmup:
            empty += on_hand == 0
            lost += demand - sold
            wanted += demand
            value += on_hand * world.price
        available = on_hand + on_order
        quantity = np.where(
            available <= levels.reorder[day], np.maximum(levels.target[day] - available, 0), 0
        )
        first_part = np.ceil(quantity * split[day])
        due = day + 1 + delays[day]
        arrivals[due, seed_index, product_index] += first_part
        arrivals[due + extra[day], seed_index, product_index] += quantity - first_part
        on_order += quantity
        orders += quantity > 0
    counted = world.days - warmup
    return Outcome(empty / counted, lost, wanted, value / counted, orders)


def curve(outcomes: Sequence[Outcome]) -> pd.DataFrame:
    """One row per safety factor."""
    return pd.DataFrame(
        {
            "stock_value": [o.stock_value for o in outcomes],
            "empty_share": [o.empty_share for o in outcomes],
            "fill_rate": [o.fill_rate for o in outcomes],
            "orders": [float(o.orders.sum(axis=1).mean()) for o in outcomes],
        }
    )


def at_value(outcomes: Sequence[Outcome], stock_value: float) -> Outcome:
    """Outcome of a policy at a given average stock value, between two simulated factors."""
    values = [o.stock_value for o in outcomes]
    if not values[0] <= stock_value <= values[-1]:
        raise ValueError(f"{stock_value:.0f} is outside {values[0]:.0f} to {values[-1]:.0f}.")
    upper = int(np.searchsorted(values, stock_value).clip(1, len(values) - 1))
    a, b = outcomes[upper - 1], outcomes[upper]
    share = (stock_value - values[upper - 1]) / (values[upper] - values[upper - 1])
    return Outcome(
        *(
            (1 - share) * getattr(a, name) + share * getattr(b, name)
            for name in ("empty", "lost", "wanted", "value", "orders")
        )
    )
