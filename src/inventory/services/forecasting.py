"""Demand forecasts with a measured error.

Two methods can be chosen with the FORECAST_MODEL setting (docs/adr/0004):

chronos-2  a pretrained time-series model, the most accurate on the public data. It needs PyTorch
           and is fast on a graphics card.
blend      the mean of three light models that fail in different ways: a weekday average,
           exponential smoothing and one gradient-boosted model trained on all products.

The error is measured by a rolling backtest and feeds the safety stock.

Input and output are plain tables, so that the nightly job and the public-data evaluation run
exactly the same code. A panel is a DataFrame with one row per day and one column per series.
Missing values mark days on which demand could not be observed because the shelf was empty.
"""

import os
import warnings
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from functools import lru_cache, partial
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

Floats = NDArray[np.float64]
WEEK = 7
NAIVE = "seasonal naive"
AVERAGE = "weekday average"
ETS = "AutoETS"
BOOSTED = "LightGBM"
BLEND = "blend"
CHRONOS = "chronos-2"
MEMBERS = (AVERAGE, ETS, BOOSTED)
AVERAGE_WEEKS = 8
MIN_HISTORY_DAYS = 8 * WEEK
CHRONOS_SOURCE = ("amazon/chronos-2", "915ec4364a8c2ad819c5cbfaf17fb092943969b0")
CHRONOS_CONTEXT = 512
CHRONOS_BATCH = 256
CHRONOS_QUANTILES = [round(0.05 * step, 2) for step in range(1, 20)]
BAND = 0.8


def fill_unobserved(panel: pd.DataFrame) -> pd.DataFrame:
    """Replace the days without stock by the usual demand of the same weekday.

    Counting them as zero would teach the models that nobody wants a product that sells out.
    """
    if not panel.isna().to_numpy().any():
        return panel
    weekday = pd.DatetimeIndex(panel.index).dayofweek
    usual = panel.groupby(weekday).transform(
        lambda s: s.rolling(AVERAGE_WEEKS, min_periods=1).mean().ffill().bfill()
    )
    return panel.fillna(usual).fillna(0.0)


def long_table(panel: pd.DataFrame) -> pd.DataFrame:
    """Table with the columns expected by the forecasting libraries."""
    days, series = panel.shape
    return pd.DataFrame(
        {
            "unique_id": np.repeat(np.arange(series), days),
            "ds": np.tile(pd.DatetimeIndex(panel.index).to_numpy(), series),
            "y": panel.to_numpy(dtype="float64").T.ravel(),
        }
    )


def _seasonal_naive(panel: pd.DataFrame, horizon: int) -> Floats:
    last = panel.to_numpy(dtype="float64")[-WEEK:]
    return last[np.arange(horizon) % WEEK].T


def _weekday_average(panel: pd.DataFrame, horizon: int) -> Floats:
    """Mean of the last weeks, by weekday. Recent weeks weigh more."""
    values = panel.to_numpy(dtype="float64")
    weeks = min(len(values) // WEEK, AVERAGE_WEEKS)
    blocks = values[-weeks * WEEK :].reshape(weeks, WEEK, -1)
    weights = 0.85 ** np.arange(weeks)[::-1]
    profile = np.average(blocks, axis=0, weights=weights)
    return np.asarray(profile[np.arange(horizon) % WEEK].T, dtype="float64")


def _smoothing(panel: pd.DataFrame, horizon: int) -> Floats:
    """Exponential smoothing with a weekly pattern."""
    from statsforecast import StatsForecast  # noqa: PLC0415 - slow import, worker only
    from statsforecast.models import AutoETS, SeasonalNaive  # noqa: PLC0415

    # No trend component: over a few weeks a wrong trend costs more than a missing one.
    engine = StatsForecast(
        models=[AutoETS(season_length=WEEK, model="ZNA", alias=ETS)],
        freq="D",
        n_jobs=1,
        fallback_model=SeasonalNaive(season_length=WEEK),
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        table = engine.forecast(df=long_table(panel), h=horizon).sort_values(["unique_id", "ds"])
    return table[ETS].to_numpy(dtype="float64").reshape(panel.shape[1], horizon)


def _boosted(panel: pd.DataFrame, horizon: int) -> Floats:
    """One gradient-boosted model trained on every series together."""
    import lightgbm as lgb  # noqa: PLC0415 - slow import, worker only
    from mlforecast import MLForecast  # noqa: PLC0415
    from mlforecast.lag_transforms import ExponentiallyWeightedMean, RollingMean  # noqa: PLC0415

    # Series are divided by their recent level, so that large and small sellers look alike.
    level = panel.tail(26 * WEEK).mean().to_numpy(dtype="float64")
    level = np.where(level > 0, level, 1.0)
    model = lgb.LGBMRegressor(
        objective="tweedie",
        tweedie_variance_power=1.3,
        n_estimators=250,
        learning_rate=0.05,
        num_leaves=31,
        min_child_samples=80,
        subsample=0.8,
        subsample_freq=1,
        colsample_bytree=0.8,
        reg_lambda=1.0,
        n_jobs=1,
        random_state=7,
        verbosity=-1,
        deterministic=True,
    )
    engine = MLForecast(
        models={BOOSTED: model},
        freq="D",
        lags=[1, 7, 14, 21, 28],
        lag_transforms={
            1: [
                RollingMean(7, min_samples=1),
                RollingMean(28, min_samples=1),
                RollingMean(91, min_samples=1),
                ExponentiallyWeightedMean(0.1),
            ],
            7: [RollingMean(28, min_samples=1)],
        },
        date_features=["dayofweek", "day"],
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        engine.fit(long_table(panel.div(level, axis=1)), static_features=[])
        table = engine.predict(horizon).sort_values(["unique_id", "ds"])
    scaled = table[BOOSTED].to_numpy(dtype="float64").reshape(panel.shape[1], horizon)
    return np.asarray(scaled * level[:, None], dtype="float64")


@lru_cache(maxsize=1)
def _chronos_pipeline() -> Any:
    import torch  # noqa: PLC0415 - optional dependency, worker only
    from chronos import Chronos2Pipeline  # noqa: PLC0415

    return Chronos2Pipeline.from_pretrained(
        CHRONOS_SOURCE[0],
        revision=CHRONOS_SOURCE[1],
        device_map="cuda" if torch.cuda.is_available() else "cpu",
        dtype=torch.float32,
    )


def _pretrained(panel: pd.DataFrame, horizon: int) -> Floats:
    """Chronos-2, without training. The mean of its quantiles stands for the expected demand."""
    recent = panel.to_numpy(dtype="float32")[-CHRONOS_CONTEXT:]
    quantiles, _ = _chronos_pipeline().predict_quantiles(
        [{"target": row} for row in recent.T],
        prediction_length=horizon,
        quantile_levels=CHRONOS_QUANTILES,
        batch_size=CHRONOS_BATCH,
    )
    return np.stack([q[0].float().cpu().numpy().mean(axis=1) for q in quantiles]).astype("float64")


FUNCTIONS: dict[str, Callable[[pd.DataFrame, int], Floats]] = {
    NAIVE: _seasonal_naive,
    AVERAGE: _weekday_average,
    ETS: _smoothing,
    BOOSTED: _boosted,
    CHRONOS: _pretrained,
}


def predict(
    panel: pd.DataFrame, horizon: int, names: Sequence[str] = (NAIVE, BLEND)
) -> dict[str, Floats]:
    """Forecast every series with every requested model. Arrays are (series, horizon)."""
    filled = fill_unobserved(panel)
    needed = {*names, *(MEMBERS if BLEND in names else ())} - {BLEND}
    parts = {
        name: np.maximum(np.nan_to_num(FUNCTIONS[name](filled, horizon)), 0.0) for name in needed
    }
    if BLEND in names:
        parts[BLEND] = np.mean([parts[name] for name in MEMBERS], axis=0)
    return {name: parts[name] for name in names}


def _predict_at(
    panel: pd.DataFrame, horizon: int, names: Sequence[str], cutoff: int
) -> dict[str, Floats]:
    return predict(panel.iloc[:cutoff], horizon, names)


def _limit_threads() -> None:
    """Each worker process uses one core; the number of processes sets the load."""
    for variable in ("OMP_NUM_THREADS", "NUMBA_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[variable] = "1"


def rolling(
    panel: pd.DataFrame,
    cutoffs: Sequence[int],
    horizon: int,
    names: Sequence[str] = (NAIVE, BLEND),
    processes: int = 1,
) -> dict[str, Floats]:
    """Forecast from several past days, each time with only the data known on that day.

    `cutoffs` counts the rows that were known. Arrays are (cutoff, series, horizon).
    """
    work = partial(_predict_at, panel, horizon, tuple(names))
    # The pretrained model is loaded once and already uses the whole device.
    if processes > 1 and len(cutoffs) > 1 and CHRONOS not in names:
        with ProcessPoolExecutor(min(processes, len(cutoffs)), initializer=_limit_threads) as pool:
            parts = list(pool.map(work, cutoffs))
    else:
        parts = [work(cutoff) for cutoff in cutoffs]
    return {name: np.stack([part[name] for part in parts]) for name in names}


def actuals(panel: pd.DataFrame, cutoffs: Sequence[int], horizon: int) -> Floats:
    """What really happened after each cutoff, in the shape of `rolling`."""
    values = panel.to_numpy(dtype="float64")
    return np.stack([values[c : c + horizon].T for c in cutoffs])


def weekly_errors(forecast: Floats, actual: Floats) -> Floats:
    """Forecast minus reality for the total of each full week, shape (cutoff, series, week)."""
    weeks = forecast.shape[2] // WEEK
    shape = (*forecast.shape[:2], weeks, WEEK)
    difference = (forecast - actual)[:, :, : weeks * WEEK].reshape(shape)
    # A week with an unobserved day is not a fair test.
    return np.asarray(difference.sum(axis=3), dtype="float64")


def mean_absolute(errors: Floats) -> Floats:
    """Mean absolute error per series, ignoring the unobserved weeks."""
    flat = np.abs(np.moveaxis(errors, 1, 0).reshape(errors.shape[1], -1))
    observed = ~np.isnan(flat)
    counts = observed.sum(axis=1)
    totals = np.where(observed, flat, 0.0).sum(axis=1)
    return np.divide(totals, counts, out=np.full(len(flat), np.nan), where=counts > 0)


def daily_error_std(errors: Floats) -> Floats:
    """Error of the weekly totals, expressed per day, per series.

    Weekly totals keep the link between neighbouring days, which a daily error would ignore.
    """
    flat = np.moveaxis(errors, 1, 0).reshape(errors.shape[1], -1)
    counts = np.maximum((~np.isnan(flat)).sum(axis=1), 1)
    squares = np.where(np.isnan(flat), 0.0, flat**2).sum(axis=1)
    return np.asarray(np.sqrt(squares / counts / WEEK), dtype="float64")


@dataclass(frozen=True, slots=True)
class Forecast:
    """Forecast of every series: mean and band are (series, horizon), the errors (series,)."""

    mean: Floats
    low: Floats
    high: Floats
    mae: Floats
    naive_mae: Floats
    error_std: Floats


def forecast(
    panel: pd.DataFrame, horizon: int, model: str = BLEND, windows: int = 8, processes: int = 1
) -> Forecast:
    """Forecast the future and measure the error of the same method on the last weeks."""
    if len(panel) < MIN_HISTORY_DAYS:
        raise ValueError(f"At least {MIN_HISTORY_DAYS} days of history are needed.")
    test_days = 2 * WEEK
    cutoffs = [
        cutoff
        for back in range(windows)
        if (cutoff := len(panel) - test_days - WEEK * back) >= MIN_HISTORY_DAYS - test_days
    ]
    backtest = rolling(panel, cutoffs, test_days, (NAIVE, model), processes)
    actual = actuals(panel, cutoffs, test_days)
    errors = {name: weekly_errors(values, actual) for name, values in backtest.items()}
    mean = predict(panel, horizon, (model,))[model]
    daily = np.moveaxis(actual - backtest[model], 1, 0).reshape(panel.shape[1], -1)
    tail = (1 - BAND) / 2
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        below, above = np.nan_to_num(np.nanquantile(daily, [tail, 1 - tail], axis=1))
    return Forecast(
        mean=mean,
        low=np.maximum(mean + np.minimum(below, 0)[:, None], 0.0),
        high=mean + np.maximum(above, 0)[:, None],
        mae=np.nan_to_num(mean_absolute(errors[model])),
        naive_mae=np.nan_to_num(mean_absolute(errors[NAIVE])),
        error_std=daily_error_std(errors[model]),
    )
