import numpy as np
import pandas as pd
import pytest

from inventory.services import forecasting as fc


@pytest.fixture(scope="module")
def panel():
    """Three products: weekly pattern, irregular, constant."""
    rng = np.random.default_rng(3)
    days = pd.date_range("2026-01-05", periods=182, name="day")
    weekly = np.tile([10.0, 8, 8, 6, 12, 3, 0], 26) + rng.normal(0, 0.8, 182).clip(-2, 2)
    irregular = np.where(rng.random(182) < 0.2, rng.integers(1, 6, 182), 0)
    return pd.DataFrame(
        {"weekly": weekly.clip(0), "irregular": irregular, "constant": 5.0}, index=days
    ).astype(float)


def test_unobserved_days_get_the_usual_demand_of_that_weekday():
    days = pd.date_range("2026-01-05", periods=28)
    values = pd.DataFrame({"a": np.tile([7.0, 1, 1, 1, 1, 0, 0], 4)}, index=days)
    values.iloc[21] = np.nan
    assert fc.fill_unobserved(values).iloc[21, 0] == 7
    assert fc.fill_unobserved(values.assign(a=np.nan))["a"].tolist() == [0.0] * 28


def test_every_model_returns_plausible_values(panel):
    names = (fc.NAIVE, *fc.MEMBERS, fc.BLEND)
    result = fc.predict(panel, 14, names)
    assert tuple(result) == names
    for name, values in result.items():
        assert values.shape == (3, 14), name
        assert (values >= 0).all(), name
        # The boosted model learns from all series together and follows each one less closely.
        tolerance = 2.0 if name in {fc.BOOSTED, fc.BLEND} else 0.6
        assert values[2] == pytest.approx(np.full(14, 5.0), abs=tolerance), name
    assert result[fc.BLEND] == pytest.approx(np.mean([result[n] for n in fc.MEMBERS], axis=0))


def test_seasonal_models_follow_the_week(panel):
    result = fc.predict(panel, 7, [fc.NAIVE, fc.AVERAGE, fc.ETS])
    for name in (fc.AVERAGE, fc.ETS):
        assert result[name][0] == pytest.approx([10, 8, 8, 6, 12, 3, 0], abs=1.0), name
    assert result[fc.NAIVE][0].tolist() == panel["weekly"].tail(7).tolist()


def test_forecast_uses_only_the_past(panel):
    changed = panel.copy()
    changed.iloc[150:] = 999
    names = [fc.NAIVE, fc.AVERAGE, fc.ETS]
    before = fc.rolling(panel, [150], 14, names)
    after = fc.rolling(changed, [150], 14, names)
    for name in names:
        assert (before[name] == after[name]).all()


def test_weekly_errors_and_mean_absolute_by_hand():
    forecast = np.zeros((1, 2, 14))
    actual = np.zeros((1, 2, 14))
    actual[0, 0, :7] = 1  # week total 7
    actual[0, 0, 7:] = -2  # week total -14
    actual[0, 1, 3] = np.nan
    actual[0, 1, 7:] = 1
    errors = fc.weekly_errors(forecast, actual)
    assert errors[0, 0].tolist() == [-7, 14]
    assert np.isnan(errors[0, 1, 0])
    assert fc.mean_absolute(errors).tolist() == [10.5, 7]


def test_error_per_day_by_hand():
    # Two weekly errors of 7 and -14 pieces: sqrt((49 + 196) / 2 / 7) = 4.1833
    errors = np.array([[[7.0, -14.0], [np.nan, 14.0]]])
    assert fc.daily_error_std(errors) == pytest.approx([4.1833, 5.2915], abs=1e-4)


def test_full_forecast_has_an_ordered_band(panel):
    result = fc.forecast(panel, 21, windows=3)
    assert result.mean.shape == (3, 21)
    assert (result.low <= result.mean).all()
    assert (result.mean <= result.high).all()
    assert (result.low >= 0).all()
    assert result.mae[0] <= result.naive_mae[0]


def test_short_history_is_refused(panel):
    with pytest.raises(ValueError, match="56 days"):
        fc.forecast(panel.head(40), 14)
