"""Formulas checked against values computed by hand."""

from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from inventory.services import planning
from inventory.services.planning import Policy, Position, Urgency

TODAY = date(2026, 6, 1)
NINETY_FIVE = Policy(service_level=0.95)


def position(**values):
    base = {"on_hand": 100, "on_order": 0, "lead_days": 9, "lead_spread_days": 0, "unit_cost": 10}
    return Position(**{**base, **values})


@pytest.mark.parametrize(("level", "z"), [(0.5, 0.0), (0.95, 1.644854), (0.99, 2.326348)])
def test_safety_factor_matches_the_normal_table(level, z):
    assert planning.safety_factor(level) == pytest.approx(z, abs=1e-5)


@pytest.mark.parametrize("level", [0.49, 1.0, 1.2])
def test_safety_factor_refuses_impossible_levels(level):
    with pytest.raises(ValueError, match="service level"):
        planning.safety_factor(level)


def test_safety_stock_by_hand():
    # 9 days, sigma 4 per day, 20 per day, delivery spread 2 days:
    # sqrt(9 * 16 + (20 * 2)^2) = sqrt(1744) = 41.7612; times 1.644854 = 68.691
    assert planning.safety_stock(0.95, 4, 9, 20, 2) == pytest.approx(68.691, abs=0.001)
    # Only the demand is uncertain: 1.644854 * 4 * 3 = 19.738
    assert planning.safety_stock(0.95, 4, 9, 20, 0) == pytest.approx(19.738, abs=0.001)


def test_economic_order_quantity_by_hand():
    # sqrt(2 * 1000 * 50 / 4) = sqrt(25000) = 158.114
    assert planning.economic_order_quantity(1000, 50, 4) == pytest.approx(158.114, abs=0.001)
    assert planning.economic_order_quantity(0, 50, 4) == 0
    with pytest.raises(ValueError, match="holding cost"):
        planning.economic_order_quantity(10, 50, 0)


@pytest.mark.parametrize(
    ("need", "minimum", "pack", "expected"),
    [
        (0, 5, 5, 0),
        (-3, 5, 5, 0),
        (1, 5, 5, 5),
        (11, 5, 5, 15),
        (10, 5, 5, 10),
        (7.2, 1, 1, 8),
        (3, 10, 4, 12),
    ],
)
def test_order_terms(need, minimum, pack, expected):
    assert planning.round_to_order_terms(need, minimum, pack) == expected


def test_days_until_empty():
    assert planning.days_until_empty(10, [4, 4, 4]) == pytest.approx(2.5)
    assert planning.days_until_empty(8, [4, 4, 4]) == pytest.approx(2.0)
    assert planning.days_until_empty(0, [4]) == 0
    assert planning.days_until_empty(-2, [4]) == 0
    assert planning.days_until_empty(13, [4, 4, 4]) is None
    assert planning.days_until_empty(5, [0, 0]) is None


def test_advice_by_hand():
    # 10 a day for 60 days, sigma 3, lead 9 + 1 review day = 10 days.
    # Lead demand 100, safety stock 1.644854 * 3 * sqrt(10) = 15.604, reorder point 116.
    # EOQ = sqrt(2 * 3650 * 60 / (10 * 0.25)) = 418.57
    advice = planning.advise(position(on_hand=80), [10.0] * 60, 3.0, TODAY, NINETY_FIVE)
    assert (advice.lead_demand, advice.safety_stock, advice.reorder_point) == (100, 16, 116)
    assert advice.order_quantity == 419
    # 116 + 418.57 - 80 = 454.57
    assert advice.suggested_quantity == 455
    assert advice.needs_order
    assert advice.urgency == Urgency.ORDER_NOW
    assert advice.days_of_cover == 8
    assert advice.stockout_on == date(2026, 6, 9)
    assert advice.order_by == TODAY


def test_order_date_counts_back_from_the_reorder_point():
    # 200 - 116 = 84 pieces above the reorder point: 8.4 days.
    advice = planning.advise(position(on_hand=200), [10.0] * 60, 3.0, TODAY, NINETY_FIVE)
    assert advice.suggested_quantity == 0
    assert advice.order_by == date(2026, 6, 9)
    assert advice.urgency == Urgency.HEALTHY
    assert (
        planning.advise(position(on_hand=180), [10.0] * 60, 3.0, TODAY, NINETY_FIVE).urgency
        == Urgency.SOON
    )


def test_open_orders_count():
    assert not planning.advise(
        position(on_hand=60, on_order=200), [10.0] * 60, 3, TODAY, NINETY_FIVE
    ).needs_order


def test_exactly_at_the_reorder_point_it_is_time_to_order():
    assert planning.advise(position(on_hand=116), [10.0] * 60, 3, TODAY, NINETY_FIVE).needs_order
    assert not planning.advise(
        position(on_hand=117), [10.0] * 60, 3, TODAY, NINETY_FIVE
    ).needs_order


def test_balanced_service_level_by_hand():
    # 1000 a year in orders of 100, spread 20, 40 MAD a piece held at 25 %, 120 MAD per stock-out:
    # 1000 * 120 / (2.506628 * 100 * 10 * 20) = 2.393654; k = sqrt(2 * ln 2.393654) = 1.321266
    level = planning.balanced_service_level(1000, 100, 20, 40, 0.25, 120)
    assert level == pytest.approx(0.906793, abs=1e-5)
    assert planning.balanced_service_level(1000, 100, 20, 4, 0.25, 120) > level
    assert planning.balanced_service_level(1000, 100, 20, 4000, 0.25, 120) == 0.5
    assert planning.balanced_service_level(0, 100, 20, 40, 0.25, 120) == 0.5
    assert planning.balanced_service_level(1e9, 1, 1, 0.01, 0.25, 1e6) == planning.MAX_SERVICE_LEVEL


def test_cheap_products_are_protected_better():
    cheap = planning.advise(position(unit_cost=5), [10.0] * 60, 3.0, TODAY)
    dear = planning.advise(position(unit_cost=500), [10.0] * 60, 3.0, TODAY)
    assert cheap.service_level > dear.service_level


def test_special_situations():
    empty = planning.advise(position(on_hand=0), [2.0] * 60, 1, TODAY)
    assert (empty.urgency, empty.stockout_on, empty.days_of_cover) == (Urgency.OUT, TODAY, 0)
    idle = planning.advise(position(on_hand=0), [0.0] * 60, 0, TODAY)
    waiting = planning.advise(
        position(on_hand=0, on_order=900), [10.0] * 60, 3.0, TODAY, NINETY_FIVE
    )
    assert (waiting.urgency, waiting.suggested_quantity) == (Urgency.OUT, 0)
    assert (idle.urgency, idle.suggested_quantity, idle.stockout_on) == (Urgency.NO_DEMAND, 0, None)
    assert planning.advise(position(on_hand=5), [0.0] * 60, 0, TODAY).days_of_cover is None
    full = planning.advise(position(on_hand=2000), [10.0] * 60, 3, TODAY, NINETY_FIVE)
    assert (full.urgency, full.days_of_cover, full.order_by) == (Urgency.EXCESS, 200, None)
    with pytest.raises(ValueError, match="empty"):
        planning.advise(position(), [], 1, TODAY)


def test_lead_time_longer_than_the_forecast_uses_the_average():
    advice = planning.advise(position(lead_days=29), [2.0, 4.0], 0, TODAY)
    assert advice.lead_demand == pytest.approx(90)


@given(
    on_hand=st.integers(0, 5000),
    demand=st.lists(st.floats(0, 200), min_size=7, max_size=60),
    sigma=st.floats(0, 50),
    lead=st.integers(1, 40),
    pack=st.integers(1, 24),
)
def test_advice_is_always_consistent(on_hand, demand, sigma, lead, pack):
    advice = planning.advise(
        position(on_hand=on_hand, lead_days=lead, pack_size=pack), demand, sigma, TODAY
    )
    assert advice.reorder_point >= advice.lead_demand
    assert advice.suggested_quantity % pack == 0
    if advice.suggested_quantity:
        assert on_hand <= advice.reorder_point < on_hand + advice.suggested_quantity
        assert advice.order_by == TODAY
    if advice.order_by and advice.stockout_on:
        assert advice.order_by <= advice.stockout_on


@given(st.floats(0.5, 0.99), st.floats(0.5, 0.99), st.floats(0.1, 50), st.floats(1, 60))
def test_safety_stock_grows_with_the_service_level(a, b, sigma, lead):
    low, high = sorted((a, b))
    assert planning.safety_stock(low, sigma, lead, 1, 1) <= planning.safety_stock(
        high, sigma, lead, 1, 1
    )


def test_policy_changes_the_advice():
    strict = planning.advise(position(), [10.0] * 60, 3, TODAY, Policy(service_level=0.99))
    assert (
        strict.safety_stock
        > planning.advise(position(), [10.0] * 60, 3, TODAY, NINETY_FIVE).safety_stock
    )
