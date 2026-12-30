# Performance

Measured on 28 and 29 December 2026 on one laptop: Intel Core i7-13620H, 32 GB of memory, NVIDIA
RTX 5060 Laptop with 8 GB, Windows 11 with Docker Desktop, on mains power. Each section names the
command that repeats it.

## Forecasts on real sales

The demo company cannot prove that forecasts work, because its demand is generated. The results below
use [Online Retail II](https://doi.org/10.24432/C5CG6D), the sales of a British online shop from
December 2009 to December 2011.

- Cancellations, returns and test codes are removed and exceptional bulk orders are capped, by written
  rules in [`evaluation/data.py`](../src/evaluation/data.py). 400 products have enough history.
- Every choice was made on the first year. The second year, 10 December 2010 to 9 December 2011, gives
  the numbers below: 49 forecast dates, one per week, 28 days ahead.
- MASE is the error divided by the error of a simple guess on earlier data. Lower is better. Brackets
  hold the 95 % interval over products.

| Method | MASE | Better than last week for | Trained in advance |
|---|---|---|---|
| **Chronos-2** | **0.592** [0.554, 0.632] | **90 %** of products | yes |
| TimesFM 2.5 | 0.598 [0.562, 0.635] | 87 % | yes |
| Weekday average | 0.702 [0.653, 0.757] | 82 % | no |
| TSB | 0.708 [0.659, 0.761] | 86 % | no |
| AutoETS | 0.734 [0.692, 0.780] | 68 % | no |
| Theta | 0.738 [0.688, 0.794] | 82 % | no |
| Default: AutoETS, weekday average and LightGBM together | 0.767 [0.718, 0.819] | 70 % | no |
| Repeating last week | 0.792 [0.737, 0.850] | | no |
| Croston | 0.840 [0.768, 0.919] | 76 % | no |
| LightGBM alone | 0.917 [0.855, 0.978] | 43 % | no |

The default was the best method without pretraining in the first year (0.942). In the second year a
plain weekday average beat it. The default was not changed afterwards, because that would mean choosing
with the answers in hand. With a graphics card, Chronos-2 is the better choice.

    uv run python -m evaluation.report final

## Orders on real sales

The replay runs the shop day by day for the held-out year with random delivery times and partial
deliveries, and no knowledge of the future. A comparison is fair only when both sides tie up the same
money, so every method is scaled to the same average stock value (433,917). Results are over 20 random
seeds.

| Method | Days with an empty shelf, per 100 | Pieces delivered |
|---|---|---|
| Fixed reorder level, tuned on the first year | 1.15 [0.95, 1.34] | 95.9 % [94.6, 96.9] |
| Fixed reorder level, balanced by cost | **1.05** [0.86, 1.24] | 95.9 % [94.6, 97.1] |
| Average of 28 days | 1.95 [1.79, 2.12] | 95.4 % [94.7, 96.0] |
| **StockPilot with Chronos-2** | 1.17 [1.02, 1.34] | **97.0 %** [96.2, 97.6] |
| StockPilot with the default forecast | 1.27 [1.12, 1.42] | 96.4 % [95.6, 97.1] |

- **Empty shelves: no difference.** The interval of the difference to the tuned level runs from 0.14
  days less to 0.20 days more.
- **Pieces delivered: better.** With Chronos-2 the gain is 0.3 to 2.0 percentage points. With the default
  forecast the interval includes zero.
- In the first year, where the settings were chosen, the difference was larger: 3.45 empty days against
  4.75. That result is not a proof, for the same reason.

The amount of stock changes the picture:

![Share of the wanted pieces delivered for each average stock value: StockPilot and a fixed reorder level](images/stock-curve.svg)

| Average stock value | Empty days per 100: StockPilot, fixed | Pieces delivered: StockPilot, fixed |
|---|---|---|
| 200,000 | 5.66, 6.51 | 85.6 %, 82.3 % |
| 300,000 | 2.45, 2.76 | 93.1 %, 90.7 % |
| 433,917 | 1.17, 1.15 | 97.0 %, 95.9 % |

StockPilot helps most when money is short. Above about 450,000 a fixed level leaves fewer shelves empty.

**Limits.** This is one shop, and gifts sell differently from bearings. The held-out year was looked at
twice: first with the default forecast, then with Chronos-2. The pretrained models may have
seen this public data.

## Forecast time, processor and graphics card

298 series of the demo company, 18 months of days, including the backtest:

| Method | Runs on | Time |
|---|---|---|
| Default models | Processor, 6 processes | 29.9 s |
| Chronos-2 | RTX 5060 Laptop | 13 s |

## Language model of the assistant

Gemma 4 E4B, 4-bit, the same questions about the demo company:

| Runs on | Half of the answers within | 95 % within |
|---|---|---|
| RTX 5060 Laptop, 40 questions | 1.2 s | 3.0 s |
| Processor only, 5 questions | 17.6 s | 45 s, the slowest |

The same model file was also served with llama.cpp. Ollama is the default because it is faster here and
downloads the model by itself. Any server with the OpenAI interface can be chosen in `.env`.

| Server | Correct, of 70 | Median time, usual questions | 95 % within |
|---|---|---|---|
| Ollama 0.40 | 67 | 1.2 s | 3.0 s |
| llama.cpp b13741 | 66 | 2.5 s | 7.5 s |

Ollama also loads a small draft model that comes with Gemma, which explains a part of the difference.

Models are compared in [MODELS.md](MODELS.md).

## Load

50 people browse a catalogue of 10,000 products for one minute, after a warm-up. Each opens a page and
waits 0.5 to 1.5 seconds. Everything runs on the same laptop: Gunicorn with 4 processes of 2 threads,
PostgreSQL, Redis and the load generator.

| Page | p50 | p95 | p99 |
|---|---|---|---|
| Overview | 16 ms | 44 ms | 77 ms |
| Product list, random page | 37 ms | 81 ms | 106 ms |
| Search | 47 ms | 90 ms | 139 ms |
| One product | 20 ms | 54 ms | 86 ms |

39 requests per second, no failed request in 3,325. The target is 150 ms for p95, and the test fails
above it. The overview keeps its figures until the stock changes; computing them again for 10,000
products takes about two seconds for the first person who asks.

    ./scripts/bench.sh

## Queries per page

Tests fail when a page needs more queries than planned, so a list never asks the database once per row.
See [`test_query_counts.py`](../tests/integration/test_query_counts.py).

## Pages in the browser

Lighthouse 13, desktop, signed in as a manager, on the container:

| Page | Performance | Accessibility | Best practices | Layout shift |
|---|---|---|---|---|
| Overview | 100 | 100 | 100 | 0 |
| Products | 100 | 100 | 100 | 0.001 |
| One product | 100 | 100 | 100 | 0 |
| Replenishment | 100 | 100 | 100 | 0 |
| Forecasts | 100 | 100 | 100 | 0 |

## Image and start

| | |
|---|---|
| Image without the graphics card packages | 1.31 GB |
| Image with PyTorch and CUDA, for the forecasts on a graphics card | 10.6 GB |
| Build with an empty cache | 4 min 4 s |
| From empty volumes to a working website, image ready | about 1 min |

## Test coverage

| | Lines | Branches |
|---|---|---|
| Application | 90 % | 82 % |
| Services: stock, orders, forecasts, planning | 98 % | 93 % |

A mutation test changes the rules of the stock and of the planning one small step at a time and checks
that a test notices. It noticed 535 of 623 changes, 86 %, in `stock.py` and `planning.py`.
