"""Reorder arithmetic. Pure functions, no database.

Terms
Safety stock     pieces kept for demand and delivery times that turn out worse than expected.
Reorder point    expected demand until a new order arrives, plus the safety stock. When the stock on
                 hand and on order falls to this level, it is time to order.
EOQ              order size that balances the cost of ordering and the cost of holding stock.
Service level    probability that a delivery cycle ends without an empty shelf. By default it is not
                 the same for every product: see `balanced_service_level`.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from statistics import NormalDist

DAYS_PER_YEAR = 365
MIN_SERVICE_LEVEL, MAX_SERVICE_LEVEL = 0.5, 0.9995


@dataclass(frozen=True, slots=True)
class Policy:
    """Company-wide planning choices."""

    # Fixed level for every product, or None to balance it by cost.
    service_level: float | None = None
    stockout_cost: float = 120.0
    order_cost: float = 60.0
    yearly_holding_rate: float = 0.25
    # Orders are decided once a day, so stock has to last one more day than the delivery time.
    review_days: int = 1
    soon_days: int = 7
    excess_days: int = 180


class Urgency(StrEnum):
    """What to do about a product in a warehouse."""

    OUT = "out"
    ORDER_NOW = "order now"
    SOON = "order soon"
    HEALTHY = "healthy"
    EXCESS = "excess"
    NO_DEMAND = "no demand"


@dataclass(frozen=True, slots=True)
class Position:
    """Stock of one product in one warehouse, and the terms of its supplier."""

    on_hand: int
    on_order: int
    lead_days: int
    lead_spread_days: float
    unit_cost: float
    min_order_qty: int = 1
    pack_size: int = 1


@dataclass(frozen=True, slots=True)
class Advice:
    """Answer to: when will it run out, when to order, how much."""

    urgency: Urgency
    daily_demand: float
    lead_demand: float
    service_level: float
    safety_stock: int
    reorder_point: int
    order_quantity: int
    # Economic order size before it is rounded to packs and to the minimum order.
    economic_quantity: int
    # Days that the stock has to last when nothing is ordered today: delivery plus review.
    lead_days: int
    suggested_quantity: int
    days_of_cover: float | None
    stockout_on: date | None
    order_by: date | None

    @property
    def needs_order(self) -> bool:
        """True when an order is due today."""
        return self.suggested_quantity > 0


def safety_factor(service_level: float) -> float:
    """Number of standard deviations that covers the service level."""
    if not 0.5 <= service_level < 1:  # noqa: PLR2004
        raise ValueError("The service level must be at least 50 % and below 100 %.")
    return NormalDist().inv_cdf(service_level)


def lead_error_std(
    daily_error_std: float, lead_days: float, daily_demand: float, lead_spread_days: float
) -> float:
    """Spread of the demand during a delivery: sqrt(L * sigma_d^2 + d^2 * sigma_L^2)."""
    return math.sqrt(lead_days * daily_error_std**2 + (daily_demand * lead_spread_days) ** 2)


def safety_stock(
    service_level: float,
    daily_error_std: float,
    lead_days: float,
    daily_demand: float,
    lead_spread_days: float,
) -> float:
    """Safety stock for uncertain demand and uncertain delivery time: z * lead_error_std."""
    return safety_factor(service_level) * lead_error_std(
        daily_error_std, lead_days, daily_demand, lead_spread_days
    )


def balanced_service_level(
    yearly_demand: float,
    order_quantity: float,
    lead_error_std: float,
    unit_cost: float,
    yearly_holding_rate: float,
    stockout_cost: float,
) -> float:
    """Service level at which one more piece of safety stock costs as much as it saves.

    Holding one more piece for a year costs `unit_cost * yearly_holding_rate`. It saves
    `stockout_cost` each time it prevents an empty shelf, and there are `yearly_demand /
    order_quantity` chances a year. Setting both equal gives (Silver, Pyke and Thomas, "Inventory
    and Production Management in Supply Chains", cost per stock-out occasion):

        k = sqrt(2 * ln(D * B / (sqrt(2 * pi) * Q * v * r * sigma)))

    Cheap products get a high level, expensive ones a lower level, for the same money.
    """
    holding = max(unit_cost, 0.01) * yearly_holding_rate
    denominator = math.sqrt(2 * math.pi) * max(order_quantity, 1) * holding * lead_error_std
    if yearly_demand <= 0 or denominator <= 0:
        return MIN_SERVICE_LEVEL
    ratio = yearly_demand * stockout_cost / denominator
    factor = math.sqrt(2 * math.log(ratio)) if ratio > 1 else 0.0
    return min(max(NormalDist().cdf(factor), MIN_SERVICE_LEVEL), MAX_SERVICE_LEVEL)


def economic_order_quantity(
    yearly_demand: float, order_cost: float, yearly_holding_cost: float
) -> float:
    """EOQ = sqrt(2 * D * K / h)."""
    if yearly_demand <= 0:
        return 0.0
    if yearly_holding_cost <= 0:
        raise ValueError("The holding cost must be positive.")
    return math.sqrt(2 * yearly_demand * order_cost / yearly_holding_cost)


def round_to_order_terms(quantity: float, min_order_qty: int, pack_size: int) -> int:
    """Smallest quantity allowed by the supplier that covers the need."""
    if quantity <= 0:
        return 0
    needed = max(math.ceil(quantity), min_order_qty)
    return math.ceil(needed / pack_size) * pack_size


def days_until_empty(stock: float, demand: Sequence[float]) -> float | None:
    """Days until the stock is used up, or None when it outlasts the forecast.

    The demand of the last fraction of a day is spread evenly over that day.
    """
    left = float(stock)
    if left <= 0:
        return 0.0
    for day, quantity in enumerate(demand):
        if quantity >= left:
            return day + left / quantity
        left -= quantity
    return None


def _total(demand: Sequence[float], days: int) -> float:
    """Demand of the next `days`, continuing with the average beyond the forecast."""
    if days <= len(demand):
        return float(sum(demand[:days]))
    average = sum(demand) / len(demand)
    return float(sum(demand)) + average * (days - len(demand))


def advise(
    position: Position,
    demand: Sequence[float],
    daily_error_std: float,
    today: date,
    policy: Policy | None = None,
) -> Advice:
    """Turn a forecast and a stock position into reorder advice.

    `demand` holds the expected pieces per day, starting today.
    """
    policy = policy or Policy()
    if not demand:
        raise ValueError("The forecast is empty.")
    lead = position.lead_days + policy.review_days
    lead_demand = _total(demand, lead)
    daily = sum(demand) / len(demand)
    eoq = economic_order_quantity(
        daily * DAYS_PER_YEAR,
        policy.order_cost,
        max(position.unit_cost, 0.01) * policy.yearly_holding_rate,
    )
    spread = lead_error_std(daily_error_std, lead, lead_demand / lead, position.lead_spread_days)
    level = policy.service_level or balanced_service_level(
        daily * DAYS_PER_YEAR,
        round_to_order_terms(eoq, position.min_order_qty, position.pack_size),
        spread,
        position.unit_cost,
        policy.yearly_holding_rate,
        policy.stockout_cost,
    )
    safety = safety_factor(level) * spread
    reorder_point = math.ceil(lead_demand + safety)
    available = position.on_hand + position.on_order
    empty_after = days_until_empty(position.on_hand, demand)
    has_demand = lead_demand >= 0.5  # noqa: PLR2004 - rounds to at least one piece

    suggested = 0
    order_by: date | None = None
    if has_demand:
        slack = days_until_empty(available - reorder_point, demand)
        if slack is not None:
            order_by = today + timedelta(days=math.floor(slack))
        if available <= reorder_point:
            suggested = round_to_order_terms(
                reorder_point + eoq - available, position.min_order_qty, position.pack_size
            )
    if not has_demand:
        urgency = Urgency.NO_DEMAND
    elif position.on_hand == 0:
        # Also when a delivery is on its way: customers find an empty shelf today.
        urgency = Urgency.OUT
    elif suggested:
        urgency = Urgency.ORDER_NOW
    elif order_by is not None and (order_by - today).days <= policy.soon_days:
        urgency = Urgency.SOON
    elif position.on_hand > daily * policy.excess_days:
        urgency = Urgency.EXCESS
    else:
        urgency = Urgency.HEALTHY
    return Advice(
        urgency=urgency,
        daily_demand=daily,
        lead_demand=lead_demand,
        service_level=level,
        safety_stock=math.ceil(safety),
        reorder_point=reorder_point,
        order_quantity=round_to_order_terms(eoq, position.min_order_qty, position.pack_size),
        economic_quantity=math.ceil(eoq),
        lead_days=lead,
        suggested_quantity=suggested,
        days_of_cover=empty_after
        if empty_after is not None
        else (position.on_hand / daily if daily > 0 else None),
        stockout_on=today + timedelta(days=math.floor(empty_after))
        if empty_after is not None and has_demand
        else None,
        order_by=order_by,
    )
