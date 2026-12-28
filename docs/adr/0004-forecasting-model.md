# 4. How demand is forecast

Date: 2026-12-28. Status: accepted.

## Context

The reorder advice needs the demand of the next weeks for every product and warehouse, with its
uncertainty. Many products sell on a few days per month only. The demo data is generated, so it
cannot show which model is good: the generator decides the answer.

## How the choice was made

The candidates forecast the real sales of a British online shop (UCI Online Retail II, 400 products).
The rule was written before the comparison: lowest mean absolute scaled error (MASE) of the 28-day
forecast during the development period, which ends in December 2010. The following year was kept apart
for the published numbers.

| Model | MASE, development | MASE, held-out year | Products better than repeating last week |
|---|---|---|---|
| Repeat last week | 1.132 | 0.792 | |
| Average of the same weekdays | 0.948 | 0.702 | 82 % |
| Blend of three models | 0.942 | 0.767 | 70 % |
| TimesFM 2.5 | 0.873 | 0.598 | 87 % |
| **Chronos-2** | **0.869** | **0.592** | **90 %** |

## Decision

- **`chronos-2`**, the winner of the rule, is available with `FORECAST_MODEL=chronos-2`. It needs
  PyTorch, a download of several gigabytes, and is only quick on a graphics card.
- **`blend`** is the default because it runs on every computer. It is the
  mean of three forecasts: AutoETS, a weekday average and a LightGBM model trained on all products.
  Its error is measured per product by a rolling backtest and sets the safety stock.

Both write the same tables, so the screens and the advice do not change.

## Consequences

- The held-out year was looked at twice: first with the blend, then with Chronos-2. Both results are
  published in [PERFORMANCE.md](../PERFORMANCE.md).
- The blend did not beat the simple weekday average on the held-out year: 0.767 against 0.702. It did
  on the development period that chose it. That is why the pretrained model is worth the download.
- Chronos-2 and TimesFM are pretrained. Their authors do not list this dataset, but a public file from
  2011 may be in the training data. The statistical models cannot have this advantage.
