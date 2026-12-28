"""Pretrained forecasting models, used without any training on this data.

Both models learned from large public collections. Their authors do not list "Online Retail II" as
training data, but nobody outside can exclude it, so the comparison always keeps models that were
never pretrained.
"""

import time

import numpy as np
import pandas as pd
import torch

from evaluation.backtest import HORIZON, origins, save
from evaluation.data import daily_sales
from inventory.services import forecasting
from inventory.services.forecasting import Floats

TIMESFM = ("google/timesfm-2.5-200m-pytorch", "1d952420fba87f3c6dee4f240de0f1a0fbc790e3")
CONTEXT = forecasting.CHRONOS_CONTEXT
BATCH = forecasting.CHRONOS_BATCH


def chronos(panel: Floats, cutoffs: list[int]) -> Floats:
    """Chronos-2, with the same function as the product."""
    table = pd.DataFrame(panel)
    names = (forecasting.CHRONOS,)
    return forecasting.rolling(table, cutoffs, HORIZON, names)[forecasting.CHRONOS]


def timesfm(panel: Floats, cutoffs: list[int]) -> Floats:
    """TimesFM 2.5. The first output of its quantile head is the mean."""
    import timesfm as library

    model = library.TimesFM_2p5_200M_torch.from_pretrained(TIMESFM[0], revision=TIMESFM[1])
    model.compile(
        library.ForecastConfig(
            max_context=CONTEXT,
            max_horizon=HORIZON,
            normalize_inputs=True,
            use_continuous_quantile_head=True,
            infer_is_positive=True,
            per_core_batch_size=BATCH,
        )
    )
    result = []
    for cutoff in cutoffs:
        inputs = list(panel[max(0, cutoff - CONTEXT) : cutoff].T.astype("float32"))
        _, quantiles = model.forecast(horizon=HORIZON, inputs=inputs)
        result.append(quantiles[:, :, 0])
    return np.maximum(np.stack(result), 0)


def run_foundation() -> None:
    """Forecast from every origin and note the time and the video memory."""
    panel, _, _ = daily_sales()
    values = panel.to_numpy(dtype="float32")
    for name, function in {"Chronos-2": chronos, "TimesFM 2.5": timesfm}.items():
        if torch.cuda.is_available():
            torch.cuda.reset_peak_memory_stats()
        start = time.perf_counter()
        forecast = function(values, origins())
        save(name, forecast, time.perf_counter() - start)
        if torch.cuda.is_available():
            print(f"{'':18} peak video memory {torch.cuda.max_memory_allocated() / 2**20:.0f} MiB")
            torch.cuda.empty_cache()


if __name__ == "__main__":
    run_foundation()
