"""Forecasting models that were compared with the ones used by the application."""

import warnings

import pandas as pd

from inventory.services import forecasting as fc

THETA, CROSTON, TSB = "Theta", "Croston", "TSB"
CHRONOS, TIMESFM = "Chronos-2", "TimesFM 2.5"
PRETRAINED = (CHRONOS, TIMESFM)


def _with(name: str, panel: pd.DataFrame, horizon: int) -> fc.Floats:
    from statsforecast import StatsForecast, models

    model = {
        THETA: models.DynamicOptimizedTheta(season_length=fc.WEEK, alias=THETA),
        CROSTON: models.CrostonOptimized(alias=CROSTON),
        TSB: models.TSB(alpha_d=0.1, alpha_p=0.1, alias=TSB),
    }[name]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        table = StatsForecast(models=[model], freq="D", n_jobs=1).forecast(
            df=fc.long_table(panel), h=horizon
        )
    table = table.sort_values(["unique_id", "ds"])
    return table[name].to_numpy(dtype="float64").reshape(panel.shape[1], horizon)


def theta(panel: pd.DataFrame, horizon: int) -> fc.Floats:
    """Optimised Theta."""
    return _with(THETA, panel, horizon)


def croston(panel: pd.DataFrame, horizon: int) -> fc.Floats:
    """Croston, made for irregular demand."""
    return _with(CROSTON, panel, horizon)


def tsb(panel: pd.DataFrame, horizon: int) -> fc.Floats:
    """Teunter-Syntetos-Babai, made for irregular demand that can stop."""
    return _with(TSB, panel, horizon)


CLASSICAL = (fc.NAIVE, fc.AVERAGE, CROSTON, TSB, fc.ETS, fc.BOOSTED, THETA)
EXTRA = {THETA: theta, CROSTON: croston, TSB: tsb}
