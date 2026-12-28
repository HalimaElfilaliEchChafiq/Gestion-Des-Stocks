"""Eighteen months of trading, simulated day by day.

The shop reorders with a fixed level per product, the way a spreadsheet would. Products whose
demand grows therefore run short, and products that went out of fashion pile up: exactly the
situations the application is meant to show.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum

import numpy as np
from numpy.typing import NDArray

from inventory.demo.catalogue import MAKERS, Item

DAYS = 548
# Monday to Sunday: busy from Monday to Friday, half a day on Saturday, closed on Sunday.
WEEKDAYS = np.array([1.25, 1.15, 1.1, 1.05, 1.0, 0.45, 0.0])
SITE_SHARE = (0.42, 0.58)
REORDER_DAY = 1
SUMMER = {"Filters": 0.35, "Lubricants": 0.15, "Gloves": -0.2, "Tape and sealing": 0.1}


class Event(Enum):
    """Kinds of simulated movements."""

    OPENING = ("adjustment", "Opening stock")
    RECEIPT = ("receipt", "Delivery")
    SALE = ("sale", "")
    ISSUE = ("issue", "Used by the workshop")
    RETURN = ("return", "Unused, box intact")
    OUT = ("transfer_out", "Weekly shuttle")
    IN = ("transfer_in", "Weekly shuttle")
    COUNT = ("adjustment", "Cycle count")

    @property
    def kind(self) -> str:
        """Kind of ledger movement."""
        return self.value[0]

    @property
    def reason(self) -> str:
        """Text written in the ledger."""
        return self.value[1]


@dataclass(frozen=True, slots=True)
class Movement:
    """One simulated line of the ledger."""

    day: int
    product: int
    site: int
    event: Event
    quantity: int
    balance: int
    order: int | None = None
    pair: int | None = None


@dataclass(slots=True)
class Order:
    """One simulated purchase order: product index to [ordered, received]."""

    supplier: str
    site: int
    sent: int
    expected: int
    lines: dict[int, list[int]] = field(default_factory=dict)
    closed: int | None = None


@dataclass(frozen=True, slots=True)
class History:
    """Result of the simulation."""

    movements: list[Movement]
    orders: list[Order]


def demand_rates(
    items: list[Item], first_weekday: int, rng: np.random.Generator
) -> NDArray[np.float64]:
    """Expected pieces per day, shape (days, products): level, trend, season, promotions."""
    time = np.arange(DAYS)
    weekday = WEEKDAYS[(time + first_weekday) % 7]
    rates = np.empty((DAYS, len(items)))
    for index, item in enumerate(items):
        # Most products are stable, some grow, some decline, a few stop selling.
        kind = str(rng.choice(["stable", "grows", "declines", "stops"], p=[0.62, 0.2, 0.14, 0.04]))
        change = {"stable": rng.uniform(-0.1, 0.15), "grows": rng.uniform(0.5, 1.2)}.get(
            kind, rng.uniform(-0.55, -0.35)
        )
        trend = 1 + change * time / DAYS
        if kind == "stops":
            trend = np.where(time > DAYS * rng.uniform(0.55, 0.75), 0.04, 1.0)
        season = 1 + SUMMER.get(item.family.category, 0.05) * np.sin(
            2 * np.pi * (time / 365 + rng.uniform(-0.04, 0.04))
        )
        promotion = np.ones(DAYS)
        for _ in range(rng.integers(0, 3)):
            start = rng.integers(30, DAYS - 40)
            promotion[start : start + 10] = rng.uniform(1.6, 2.2)
        level = item.daily * rng.lognormal(0, 0.25)
        rates[:, index] = level * weekday * trend * season * promotion
    return np.maximum(rates, 0.0)


def draw_demand(rates: NDArray[np.float64], rng: np.random.Generator) -> NDArray[np.int64]:
    """Random demand per day, product and site. Slow products sell rarely, but several at once."""
    demand = np.zeros((*rates.shape, len(SITE_SHARE)), dtype=np.int64)
    average = rates.mean(axis=0)
    for site, share in enumerate(SITE_SHARE):
        mean = rates * share
        regular = rng.negative_binomial(6, 6 / (6 + mean))
        size = 1 + rng.poisson(1.8, mean.shape)
        rare = np.where(rng.random(mean.shape) < np.minimum(mean / 2.8, 0.9), size, 0)
        demand[:, :, site] = np.where(average < 1.1, rare, regular)  # noqa: PLR2004
    return demand


def simulate(items: list[Item], first_weekday: int, seed: int) -> History:  # noqa: PLR0912, PLR0915
    """Trade for 18 months and return every movement and purchase order."""
    rng = np.random.default_rng(seed)
    rates = demand_rates(items, first_weekday, rng)
    demand = draw_demand(rates, rng)
    count, sites = len(items), len(SITE_SHARE)
    makers = {maker.code: maker for maker in MAKERS}
    lead = np.array([makers[i.family.supplier].lead_days for i in items])
    pack = np.array([i.family.pack for i in items])
    usual = rates[:90].mean(axis=0)[:, None] * np.array(SITE_SHARE)
    level = np.ceil(usual * (lead[:, None] + 9) * rng.uniform(1.0, 1.6, (count, 1)))
    batch = np.ceil(np.maximum(usual * 28, 3) / pack[:, None]) * pack[:, None]

    stock = (level + batch * rng.uniform(0.3, 1.0, (count, sites))).astype(int)
    on_order = np.zeros((count, sites), dtype=int)
    movements: list[Movement] = []
    orders: list[Order] = []
    deliveries: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    pairs = 0

    def move(day: int, product: int, site: int, event: Event, quantity: int, **links: int) -> None:
        stock[product, site] += quantity
        movements.append(
            Movement(day, product, site, event, quantity, int(stock[product, site]), **links)
        )

    opening, stock = stock, np.zeros((count, sites), dtype=int)
    for product in range(count):
        for site in range(sites):
            move(0, product, site, Event.OPENING, int(opening[product, site]))

    unusual = {(int(DAYS - rng.integers(6, 40)), int(p)) for p in rng.choice(count, 5, False)}
    for day in range(1, DAYS):
        weekday = (day + first_weekday) % 7
        for order_index, product, quantity in deliveries.pop(day, []):
            order = orders[order_index]
            move(day, product, order.site, Event.RECEIPT, quantity, order=order_index)
            order.lines[product][1] += quantity
            on_order[product, order.site] -= quantity
            if all(ordered == received for ordered, received in order.lines.values()):
                order.closed = day
        for product, site in np.argwhere(demand[day] > 0):
            wanted = int(demand[day, product, site])
            if (day, int(product)) in unusual:
                wanted *= 12
            sold = min(wanted, int(stock[product, site]))
            if sold:
                event = Event.ISSUE if rng.random() < 0.03 else Event.SALE  # noqa: PLR2004
                move(day, int(product), int(site), event, -sold)
                if event is Event.SALE and rng.random() < 0.006:  # noqa: PLR2004
                    move(day, int(product), int(site), Event.RETURN, 1)
        if weekday == 2:  # noqa: PLR2004 - Wednesday shuttle between the two sites
            for product, site in np.argwhere(stock == 0):
                other = 1 - int(site)
                spare = int(stock[product, other] - usual[product, other] * 14)
                quantity = min(spare, int(np.ceil(usual[product, site] * 7)))
                if quantity > 0:
                    pairs += 1
                    move(day, int(product), other, Event.OUT, -quantity, pair=pairs)
                    move(day, int(product), int(site), Event.IN, quantity, pair=pairs)
        if day % 30 == 0:
            for product in rng.choice(count, 6, False):
                site, change = int(rng.integers(sites)), int(rng.choice([-3, -2, -1, -1, 1, 2]))
                if stock[product, site] + change >= 0:
                    move(day, int(product), site, Event.COUNT, change)
        if weekday == REORDER_DAY:
            _reorder(day, stock, on_order, level, batch, items, orders, deliveries, makers, rng)
    return History(movements, orders)


def _reorder(  # type: ignore[no-untyped-def]  # noqa: PLR0913, PLR0917
    day, stock, on_order, level, batch, items, orders, deliveries, makers, rng
) -> None:
    """Send one order per supplier and site for everything at or below its fixed level."""
    needed: dict[tuple[str, int], list[int]] = defaultdict(list)
    for product, site in np.argwhere(stock + on_order <= level):
        needed[items[product].family.supplier, int(site)].append(int(product))
    for (supplier, site), products in sorted(needed.items()):
        maker = makers[supplier]
        order = Order(supplier, site, day, day + maker.lead_days)
        delay = max(round(rng.normal(maker.lead_days, float(maker.spread))), 2)
        late = delay + int(rng.integers(4, 9))
        index = len(orders)
        for product in products:
            quantity = int(batch[product, site])
            order.lines[product] = [quantity, 0]
            on_order[product, site] += quantity
            pack = items[product].family.pack
            now = quantity
            if rng.random() < 0.1 and quantity >= 2 * pack:  # noqa: PLR2004 - split delivery
                now = max(quantity // 2 // pack, 1) * pack
                deliveries[day + late].append((index, product, quantity - now))
            deliveries[day + delay].append((index, product, now))
        orders.append(order)
