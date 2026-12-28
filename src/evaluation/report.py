"""Published numbers on the public data.

    python -m evaluation.report development   tables used to make the choices
    python -m evaluation.report final         the held-out year, run after every choice was made

Both write a JSON file and a text file to `reports/`.
"""

import argparse
import json
import platform
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from evaluation import simulation as sim
from evaluation.backtest import HORIZON, load, origins
from evaluation.candidates import CHRONOS, CLASSICAL, PRETRAINED
from evaluation.data import FIRST_DAY, PRODUCTS, TEST_START, daily_sales
from inventory.services import forecasting as fc

ERROR_WINDOWS = 8
TEST_ROW = (TEST_START - FIRST_DAY).days
DEVELOPMENT_ROW = origins()[4]
FACTORS = np.arange(-1.0, 5.1, 0.25)
STOCKOUT_COSTS = np.geomspace(0.02, 2000, 26)
TUNED_EMPTY_SHARE = 0.05
BOOTSTRAPS = 2000
Rows = list[dict[str, Any]]


def blend(names: tuple[str, ...] = fc.MEMBERS) -> fc.Floats:
    """Mean of several saved forecasts."""
    return np.asarray(np.mean([load(name) for name in names], axis=0))


def all_forecasts() -> dict[str, fc.Floats]:
    """Every model that was compared."""
    return {
        **{name: load(name) for name in CLASSICAL},
        "blend without pretraining": blend(),
        **{name: load(name) for name in PRETRAINED},
        "blend + Chronos-2 + TimesFM": blend((fc.ETS, fc.BOOSTED, *PRETRAINED)),
    }


def interval(values: fc.Floats, seed: int = 5) -> list[float]:
    """95 % bootstrap interval of a mean over products."""
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, len(values), (BOOTSTRAPS, len(values)))
    return [round(float(x), 4) for x in np.quantile(values[picks].mean(axis=1), [0.025, 0.975])]


def fill_interval(result: sim.Outcome, reference: sim.Outcome | None = None) -> list[float]:
    """95 % bootstrap interval over products of the fill rate, or of its gain on a reference."""
    picks = np.random.default_rng(5).integers(0, PRODUCTS, (BOOTSTRAPS, PRODUCTS))

    def rates(outcome: sim.Outcome) -> fc.Floats:
        lost, wanted = outcome.lost.mean(axis=0), outcome.wanted.mean(axis=0)
        return np.asarray(1 - lost[picks].sum(axis=1) / wanted[picks].sum(axis=1))

    values = rates(result) - (rates(reference) if reference else 0.0)
    return [round(float(x), 4) for x in np.quantile(values, [0.025, 0.975])]


def accuracy(rows: list[int]) -> Rows:
    """Error of every model over the given origins."""
    panel, _, _ = daily_sales()
    known = origins()
    rows = [r for r in rows if r + HORIZON <= len(panel)]
    index = [known.index(r) for r in rows]
    actual = fc.actuals(panel, rows, HORIZON)
    values = panel.to_numpy()
    # Scale of the MASE: weekly seasonal-naive error inside the development year.
    weekly = values[: TEST_ROW // 7 * 7].reshape(-1, 7, values.shape[1]).sum(axis=1)
    scale = np.abs(np.diff(weekly, axis=0)).mean(axis=0)
    forecasts = all_forecasts()
    naive = fc.mean_absolute(fc.weekly_errors(forecasts[fc.NAIVE][index], actual))
    naive_daily = np.abs(forecasts[fc.NAIVE][index] - actual).mean(axis=(0, 2))
    table = []
    for name, forecast in forecasts.items():
        chosen = forecast[index]
        mae = fc.mean_absolute(fc.weekly_errors(chosen, actual))
        daily = np.abs(chosen - actual).mean(axis=(0, 2))
        table.append(
            {
                "model": name,
                "mase": round(float((mae / scale).mean()), 3),
                "mase_interval": interval(mae / scale),
                "weekly_mae": round(float(mae.mean()), 2),
                "daily_mae": round(float(daily.mean()), 2),
                "beats_naive_weekly": round(float((mae < naive).mean()), 3),
                "beats_naive_daily": round(float((daily < naive_daily).mean()), 3),
                "bias_per_day": round(float((chosen - actual).mean()), 2),
            }
        )
    return table


def past_error(forecast: fc.Floats, first: int, count: int) -> fc.Floats:
    """Daily error of each product measured on the windows that ended before each origin."""
    panel, _, _ = daily_sales()
    known, test_days = origins(), 2 * fc.WEEK
    result = []
    for i in range(first, first + count):
        past = [j for j in range(i) if known[j] + test_days <= known[i]][-ERROR_WINDOWS:]
        actual = fc.actuals(panel, [known[j] for j in past], test_days)
        result.append(
            fc.daily_error_std(fc.weekly_errors(forecast[past][:, :, :test_days], actual))
        )
    return np.stack(result)


def make_world(start: int, stop: int) -> sim.World:
    """Replay from row `start` to row `stop`."""
    panel, facts, _ = daily_sales()
    values = panel.to_numpy()
    return sim.World(
        demand=values[:stop],
        start=start,
        origins=[o for o in origins() if start <= o <= stop],
        price=facts["price"].to_numpy(),
        lead=sim.lead_times(PRODUCTS),
        reference=values[:start],
    )


Policy = Callable[[float], sim.Levels]


def policies(world: sim.World, *, all_models: bool) -> dict[str, tuple[Policy, Any]]:
    """Name to (levels for a strictness, strictness values)."""
    first, count = origins().index(world.origins[0]), len(world.origins)

    def from_forecast(values: fc.Floats, *, by_cost: bool) -> tuple[Policy, Any]:
        window, sigma = values[first : first + count], past_error(values, first, count)
        if by_cost:
            return (
                lambda c: sim.forecast_levels(world, window, sigma, sim.balanced(c, world.price))
            ), STOCKOUT_COSTS
        return (lambda z: sim.forecast_levels(world, window, sigma, sim.same_factor(z))), FACTORS

    table: dict[str, tuple[Policy, Any]] = {
        "fixed level": (lambda z: sim.fixed_levels(world, sim.same_factor(z)), FACTORS),
        "fixed level, balanced by cost": (
            lambda c: sim.fixed_levels(world, sim.balanced(c, world.price)),
            STOCKOUT_COSTS,
        ),
        "28-day average": (lambda z: sim.moving_levels(world, sim.same_factor(z)), FACTORS),
        "StockPilot": from_forecast(load(CHRONOS), by_cost=True),
        "StockPilot, same factor for all": from_forecast(load(CHRONOS), by_cost=False),
        "StockPilot without pretraining": from_forecast(blend(), by_cost=True),
    }
    if all_models:
        for name, values in all_forecasts().items():
            if name not in {"blend without pretraining", CHRONOS}:
                table[f"{name}, balanced by cost"] = from_forecast(values, by_cost=True)
    return table


def tuned_factor(seeds: int) -> float:
    """Smallest factor that keeps the fixed policy at 5 % empty days on the development period."""
    world = make_world(DEVELOPMENT_ROW, TEST_ROW)
    for factor in FACTORS:
        levels = sim.fixed_levels(world, sim.same_factor(float(factor)))
        if sim.simulate(world, levels, seeds).empty_share <= TUNED_EMPTY_SHARE:
            return float(factor)
    raise RuntimeError("No factor reaches the goal.")


def replay(world: sim.World, seeds: int, factor: float, *, all_models: bool) -> dict[str, Any]:
    """Compare all policies at the stock value of the tuned fixed policy."""
    outcomes = {
        name: [sim.simulate(world, make(float(x)), seeds) for x in grid]
        for name, (make, grid) in policies(world, all_models=all_models).items()
    }
    reference = sim.simulate(world, sim.fixed_levels(world, sim.same_factor(factor)), seeds)
    base_empty = reference.empty.mean(axis=0)
    rows: Rows = []
    for name, results in outcomes.items():
        try:
            result = (
                reference if name == "fixed level" else sim.at_value(results, reference.stock_value)
            )
        except ValueError:
            continue
        empty = result.empty.mean(axis=0)
        rows.append(
            {
                "policy": name,
                "empty_days_per_100": round(100 * result.empty_share, 2),
                "interval": [round(100 * x, 2) for x in interval(empty)],
                "difference_interval": [round(100 * x, 2) for x in interval(empty - base_empty)],
                "fill_rate": round(result.fill_rate, 4),
                "fill_interval": fill_interval(result),
                "fill_difference_interval": fill_interval(result, reference),
                "orders": round(float(result.orders.sum(axis=1).mean())),
                "seed_std": round(100 * float(result.empty.mean(axis=1).std(ddof=1)), 3),
            }
        )
    return {
        "days": world.days,
        "products": PRODUCTS,
        "seeds": seeds,
        "fixed_factor": factor,
        "stock_value": round(reference.stock_value),
        "policies": rows,
        "curves": {
            name: sim.curve(results).round(5).to_dict(orient="list")
            for name, results in outcomes.items()
            if name
            in {"fixed level", "28-day average", "StockPilot", "StockPilot without pretraining"}
        },
    }


def commit() -> str:
    """Commit of the code, marked when there are local changes."""

    def git(*command: str) -> str:
        return subprocess.run(  # noqa: S603
            ["git", *command],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    try:
        return git("rev-parse", "--short", "HEAD") + (
            "+changes" if git("status", "--porcelain") else ""
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main() -> None:
    """Command line."""
    parser = argparse.ArgumentParser()
    parser.add_argument("period", choices=["development", "final"])
    parser.add_argument("--seeds", type=int, default=20)
    args = parser.parse_args()
    panel, _, cleaning = daily_sales()
    final = args.period == "final"
    start, stop = (TEST_ROW, len(panel)) if final else (DEVELOPMENT_ROW, TEST_ROW)
    rows = [o for o in origins() if start <= o <= stop - HORIZON]
    result: dict[str, Any] = {
        "dataset": "UCI Online Retail II, CC BY 4.0, doi 10.24432/C5CG6D",
        "period": [str(panel.index[start].date()), str(panel.index[stop - 1].date())],
        "command": f"python -m evaluation.report {args.period}",
        "commit": commit(),
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "machine": f"{platform.processor()}, {platform.system()} {platform.release()}",
        "cleaning": cleaning,
        "forecast_origins": len(rows),
        "accuracy": accuracy(rows),
        "replay": replay(
            make_world(start, stop), args.seeds, tuned_factor(args.seeds), all_models=not final
        ),
    }
    folder = Path("reports")
    folder.mkdir(exist_ok=True)
    (folder / f"{args.period}.json").write_text(json.dumps(result, indent=1), encoding="utf8")
    text = [f"{' to '.join(result['period'])}, {len(rows)} origins, commit {result['commit']}"]
    for r in result["accuracy"]:
        text.append(
            f"{r['model']:30} MASE {r['mase']:.3f} {r['mase_interval']}"
            f"  weekly MAE {r['weekly_mae']:7.2f}  bias {r['bias_per_day']:+.2f}"
            f"  beats naive {r['beats_naive_weekly']:.0%} (daily {r['beats_naive_daily']:.0%})"
        )
    text.append(f"\nReplay at an average stock value of {result['replay']['stock_value']:,}")
    for r in result["replay"]["policies"]:
        text.append(
            f"{r['policy']:44} empty days per 100: {r['empty_days_per_100']:5.2f} {r['interval']}"
            f"  vs fixed {r['difference_interval']}  fill rate {r['fill_rate']:.1%}"
            f" {r['fill_interval']} vs fixed {r['fill_difference_interval']}"
            f"  orders {r['orders']}"
        )
    (folder / f"{args.period}.txt").write_text("\n".join(text) + "\n", encoding="utf8")
    sys.stdout.write("\n".join(text) + "\n")


if __name__ == "__main__":
    main()
