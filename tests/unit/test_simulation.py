import numpy as np
import pytest

from evaluation import simulation as sim
from inventory.services import planning


def world(demand, start=0, origins=(0,), price=2.0, lead=1.0):
    products = demand.shape[1]
    return sim.World(
        demand, start, list(origins), np.full(products, price), np.full(products, lead), demand
    )


def levels(w, reorder, target):
    shape = (w.days, w.demand.shape[1])
    return sim.Levels(np.full(shape, float(reorder)), np.full(shape, float(target)))


def test_demand_on_an_empty_shelf_is_lost():
    w = world(np.full((4, 1), 5.0), lead=50)
    result = sim.simulate(w, levels(w, 0, 12), seeds=3)
    # 12 pieces: 5, 5, then 2 of 5, then 0 of 5. Two evenings end with an empty shelf.
    assert result.lost.tolist() == [[8.0]] * 3
    assert result.empty.tolist() == [[0.5]] * 3
    assert result.fill_rate == pytest.approx(12 / 20)


def test_enough_stock_never_runs_out():
    w = world(np.full((100, 2), 3.0))
    result = sim.simulate(w, levels(w, 60, 90), seeds=4)
    assert result.empty_share == 0
    assert result.fill_rate == 1


def test_same_delivery_times_for_every_policy():
    w = world(np.random.default_rng(1).poisson(3, (120, 5)).astype(float), lead=6)
    a, b = (sim.simulate(w, levels(w, 20, 50), seeds=3) for _ in range(2))
    assert (a.empty == b.empty).all()


def test_policy_does_not_see_the_future():
    rng = np.random.default_rng(2)
    demand = rng.poisson(4, (200, 6)).astype(float)
    origins = list(range(100, 200, 7))
    changed = demand.copy()
    changed[150:] = 500
    safety = sim.same_factor(1.0)
    before = sim.moving_levels(world(demand, 100, origins), safety)
    after = sim.moving_levels(world(changed, 100, origins), safety)
    # Day 49 of the replay is row 149, the last unchanged one.
    assert (before.reorder[:50] == after.reorder[:50]).all()


def test_vector_and_scalar_service_levels_agree():
    daily, quantity = np.array([0.5, 4.0, 30.0]), np.array([20.0, 60.0, 300.0])
    price, spread = np.array([3.0, 40.0, 900.0]), np.array([4.0, 15.0, 80.0])
    factors = sim.balanced(120.0, price)(daily, quantity, spread)
    for i in range(3):
        level = planning.balanced_service_level(
            daily[i] * 365, quantity[i], spread[i], price[i], sim.YEARLY_HOLDING_RATE, 120.0
        )
        assert factors[i] == pytest.approx(planning.safety_factor(level))


def test_comparison_at_equal_stock_value():
    def outcome(empty, value):
        return sim.Outcome(*(np.full((1, 1), x) for x in (empty, 1.0, 10.0, value, 3.0)))

    middle = sim.at_value([outcome(0.4, 100), outcome(0.2, 200)], 150)
    assert middle.empty_share == pytest.approx(0.3)
    with pytest.raises(ValueError, match="outside"):
        sim.at_value([outcome(0.4, 100), outcome(0.2, 200)], 250)
