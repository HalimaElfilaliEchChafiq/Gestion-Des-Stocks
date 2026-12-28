"""Weekly rolling forecasts on the public data, saved once and reused by every report.

python -m evaluation.backtest            statistical models and LightGBM (CPU)
python -m evaluation.backtest foundation Chronos-2 and TimesFM 2.5 (needs the foundation group)
"""

import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from functools import partial

import numpy as np
import pandas as pd

from evaluation.candidates import CLASSICAL, EXTRA
from evaluation.data import FIRST_DAY, LAST_DAY, TEST_START, daily_sales, data_dir
from inventory.services import forecasting as fc

HORIZON = 28
# Development origins start after 26 weeks of history.
DEV_START = FIRST_DAY + pd.Timedelta(weeks=26)
PROCESSES = 6


def origins() -> list[int]:
    """Row counts known at each weekly origin, for both periods."""
    first = (DEV_START - FIRST_DAY).days
    # Aligned so that one origin falls exactly on the first test day.
    first += ((TEST_START - FIRST_DAY).days - first) % fc.WEEK
    return list(range(first, (LAST_DAY - FIRST_DAY).days + 1, fc.WEEK))


def save(name: str, values: fc.Floats, seconds: float) -> None:
    """Store one model."""
    folder = data_dir() / "forecasts"
    folder.mkdir(exist_ok=True)
    np.save(folder / f"{name.replace(' ', '_')}.npy", values.astype("float32"))
    timing = folder / "seconds.json"
    known = json.loads(timing.read_text()) if timing.exists() else {}
    timing.write_text(json.dumps({**known, name: round(seconds, 1)}, indent=1))
    print(f"{name:18} {values.shape} {seconds:8.1f} s", flush=True)


def load(name: str) -> fc.Floats:
    """Read one model."""
    path = data_dir() / "forecasts" / f"{name.replace(' ', '_')}.npy"
    return np.load(path).astype("float64")


def _at(panel: pd.DataFrame, name: str, cutoff: int) -> fc.Floats:
    known = panel.iloc[:cutoff]
    values = EXTRA[name](known, HORIZON) if name in EXTRA else fc.FUNCTIONS[name](known, HORIZON)
    return np.maximum(np.nan_to_num(values), 0.0)


def run_classical() -> None:
    """Every model that runs on a processor, one after the other, each origin in its own process."""
    panel, _, _ = daily_sales()
    with ProcessPoolExecutor(PROCESSES) as pool:
        for name in CLASSICAL:
            start = time.perf_counter()
            parts = list(pool.map(partial(_at, panel, name), origins()))
            save(name, np.stack(parts), time.perf_counter() - start)


if __name__ == "__main__":
    if "foundation" in sys.argv:
        from evaluation.foundation import run_foundation

        run_foundation()
    else:
        run_classical()
