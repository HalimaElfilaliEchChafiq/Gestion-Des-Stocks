# StockPilot

**Know what to order, before the shelf is empty.**

[![CI](https://github.com/HalimaElfilaliEchChafiq/stockpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/HalimaElfilaliEchChafiq/stockpilot/actions/workflows/ci.yml)
![Coverage 90 %](https://img.shields.io/badge/coverage-90%25-1c653a)
[![License: MIT](https://img.shields.io/badge/license-MIT-0b5f66)](LICENSE)
![Docker Compose](https://img.shields.io/badge/docker-compose-0b5f66)

[![Overview: stock value, products at risk and what to order today](docs/screenshots/overview.png)](https://halima-elfilali-portfolio.netlify.app/projects/stockpilot)

[Watch the three-minute video on the project page](https://halima-elfilali-portfolio.netlify.app/projects/stockpilot).

## Results at a glance

| Question | StockPilot | Compared with | Reproduce |
|---|---|---|---|
| Forecast error on a year of real sales (MASE, lower is better) | **0.592** with Chronos-2, 0.767 with the default models | 0.792 when repeating last week | `python -m evaluation.report final` |
| Products forecast better than repeating last week | **90 %** with Chronos-2, 70 % by default | | same |
| Pieces delivered from the shelf, same stock value | **97.0 %** (96.2 to 97.6) | 95.9 % (94.6 to 96.9) with a tuned fixed reorder level | same |
| Days with an empty shelf, per 100, same stock value | 1.17 (1.02 to 1.34) | 1.15 (0.95 to 1.34): no difference | same |
| 1,000 simultaneous sales of the last 100 pieces | **exactly 100 accepted**, never below zero | | `docker compose run --rm test` |
| Questions answered correctly by the assistant | **67 of 70** with Gemma 4 E4B | 32 of 70 without a language model | `python -m evaluation.assistant final gemma4:e4b`, then the same with `hard` |
| Product list, 10,000 products and 50 people | **81 ms** for 95 % of the requests | | `./scripts/bench.sh` |

MASE divides the error by the error of a simple guess on earlier data. The forecasts and the replay
use real sales of a British online shop, never the demo data. StockPilot did not reduce the days
with an empty shelf against a well-tuned fixed level. It delivered more pieces with the same money
on the shelf: 3.0 % missing instead of 4.1 %. All numbers, with their limits, are in
[PERFORMANCE.md](docs/PERFORMANCE.md).

## What it does and why

In many small companies the stock lives in a spreadsheet. The file says twelve, the shelf says zero,
and nobody knows why. StockPilot records every movement in a ledger that cannot be changed, so each
number can be explained. From that history it forecasts demand and says what to order, how much and
from whom.

- **A ledger, not a number.** Receipts, sales, transfers and counts are added and never edited. Click
  a quantity to see the movements behind it.
- **Safe at the same second.** Two people cannot sell the same last piece.
- **Scan to receive.** The camera of a phone or laptop reads barcodes and QR codes; labels can be
  printed.
- **Forecasts with their uncertainty** for each product and warehouse, and an error measured every night.
- **Advice you can check.** Demand until the delivery, safety stock and order size are shown line by
  line. One click turns the advice into a purchase order.
- **An assistant that only reads.** It answers in plain language from the real data and cannot change
  anything.
- **Safe import.** Every row is checked first. The correct rows are saved together after you confirm; rows with a
  problem are listed and left out.
- **Works offline.** No page asks another server for anything.

| Product | Replenishment |
|---|---|
| ![Past demand, forecast, expected stock and advice for one product](docs/screenshots/product.png) | ![What to order, grouped by supplier, with the reason](docs/screenshots/replenishment.png) |

## Architecture

![Components, from the warehouse team to the supplier](docs/images/architecture.png)

| Step | Technology | What it does there |
|---|---|---|
| Show | HTMX, Alpine.js, Tailwind CSS, ECharts | Pages that update in place, and charts |
| Scan | Browser `BarcodeDetector`, ZXing | Reads labels with the camera |
| Serve | Django, Gunicorn, Django Ninja | Pages, rights and REST API |
| Record | Stock ledger in Python | The only code that changes stock: locks, checks, adds one line |
| Store | PostgreSQL | Movements, orders and forecasts, with triggers that protect the ledger |
| Schedule | Huey, Redis | Runs the analysis every night |
| Forecast | StatsForecast, LightGBM, Chronos-2 | Expected demand and its uncertainty |
| Decide | Reorder engine in Python | Safety stock, reorder point and order size |
| Answer | Ollama, Gemma 4 E4B | Turns a question into one of fourteen read-only functions |
| Run and test | Docker Compose, GitHub Actions | Start with one command; test every change |

The orange zone is the most important rule: there is one door for stock. More in
[ARCHITECTURE.md](docs/ARCHITECTURE.md), or go straight to the decisions:

- [Stock is the sum of an append-only ledger](docs/adr/0002-append-only-ledger.md)
- [How demand is forecast](docs/adr/0004-forecasting-model.md)
- [Safety stock balanced by cost](docs/adr/0005-service-level-by-cost.md)
- [The assistant chooses functions and never writes SQL](docs/adr/0006-assistant-without-sql.md)

## Quick start with Docker

You need no account, no API key and no graphics card.

### 1. Prerequisites

- [Git](https://git-scm.com/downloads)
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) for Windows or macOS, or
  [Docker Engine](https://docs.docker.com/engine/install/) with the Compose plugin for Linux.
  Compose 2.24 or later.
- 6 GB of free memory and 5 GB of free disk space.

Start Docker Desktop and wait until it says that the engine is running.

### 2. Get the code

```sh
git clone https://github.com/HalimaElfilaliEchChafiq/stockpilot.git
cd stockpilot
```

### 3. Configure

Copy the example file. You do not have to fill in anything to try the application.

```sh
cp .env.example .env
```

In Windows PowerShell: `Copy-Item .env.example .env`

### 4. Start

```sh
docker compose up --build
```

The first start takes about 6 minutes with a fast connection: it downloads the packages, builds the
image, creates the demo company with 18 months of movements and computes the first forecasts. Later
starts take a few seconds. It is ready when you see:

```text
setup-1   | Demo company ready.
web-1     | [INFO] Listening at: http://0.0.0.0:8280
```

The demo company is generated on your computer, so there is nothing else to download.

### 5. Open the application

Go to <http://127.0.0.1:8280>. All demo accounts have the password `norda-demo-2026`:

| Name | Role | Sees |
|---|---|---|
| `nora` | Manager | Everything except people and warehouses |
| `sam` | Operator in Fès | Stock and movements |
| `ines` | Operator in both warehouses | Stock and movements |
| `paul` | Viewer | Reads only |
| `admin` | Admin | Everything |

A five-step tour, signed in as `nora`:

1. **Overview:** see what runs out before a delivery can arrive. Click the first product.
2. **Product:** compare past demand, the forecast and the expected stock. Click the big number to see
   its ledger, then **Sell** one piece and watch a new line appear.
3. **Replenishment:** tick a few lines, change a quantity and create the purchase order.
4. **Ask StockPilot** (`Ctrl+J`): click "What will run out in Fès in the next two weeks?"
5. **Import:** download the empty file, write a wrong price in it, and see how the row is explained.

`Ctrl+K` opens any product or page. The camera works on `localhost`; on another address the browser asks
for HTTPS. The API documentation is at <http://127.0.0.1:8280/api/v1/docs>.

### 6. Stop, start again or begin from zero

```sh
docker compose down        # stop and keep the data
docker compose up          # start again
docker compose down -v     # stop and delete the data
docker compose run --rm data   # create the demo company again
```

## Assistant with a language model

Without a model the assistant knows common questions. A local model understands free wording and
spelling mistakes. It is a download of 6.6 GB and needs about 9 GB of memory for Docker.

1. In `.env`, change `ASSISTANT_PROVIDER=builtin` to `ASSISTANT_PROVIDER=ollama`.
2. Run `docker compose --profile assistant up --build`.

On a processor an answer takes 10 to 45 seconds; a graphics card needs one to three.

## Graphics card

With an NVIDIA card, 8 GB of video memory and a recent driver, one more file switches on the
pretrained forecasting model and the language model:

```sh
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up --build
```

On Windows, Docker Desktop needs its WSL 2 engine. On Linux, install the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).
The image takes 10.6 GB on disk and the models 7 GB more. The first forecasts come from the default
models; click **Compute again** on the Analysis page to use Chronos-2. The first
question can take over a minute while the model loads, the next ones a few seconds. On an RTX 5060 Laptop, forecasting all
298 series takes 13 seconds with Chronos-2 and 30 seconds with the default models on six processor
cores.

## Development without Docker

You need [uv](https://docs.astral.sh/uv/getting-started/installation/),
[Node.js 22 or later](https://nodejs.org/en/download) and [pnpm](https://pnpm.io/installation).

| | Windows PowerShell | macOS and Linux |
|---|---|---|
| Install, create the demo company | `./scripts/setup.ps1` | `./scripts/setup.sh` |
| Start on <http://127.0.0.1:8280> | `./scripts/dev.ps1` | `./scripts/dev.sh` |
| Run every check | `./scripts/test.ps1` | `./scripts/test.sh` |

If PowerShell refuses to run scripts, start them with
`powershell -ExecutionPolicy Bypass -File scripts/setup.ps1`.

This version uses SQLite and needs no other service. The setup takes three to five minutes.

There is also a dev container for VS Code. On Windows, choose **Dev Containers: Clone Repository in
Container Volume**: in a shared Windows folder the setup takes about 20 minutes and a start one minute.

## Reproduce the results

The public sales data (41 MB, CC BY 4.0) is downloaded once to `.cache/stockpilot` in your home folder
and checked against a known SHA-256.

| Command | Result | Time |
|---|---|---|
| `uv run python -m evaluation.report development` | Forecast errors and order replay on the first year | about 15 min |
| `uv run python -m evaluation.report final` | The same on the held-out year | about 40 min |
| `uv run python -m evaluation.assistant final matcher` | 40 questions without a language model | 15 s |
| `uv run python -m evaluation.assistant final gemma4:e4b` | The same with Ollama running | 1 to 2 min |
| `uv run python -m evaluation.assistant hard gemma4:e4b` | The 30 harder questions | 1 to 2 min |
| `./scripts/bench.sh` | Load test with 10,000 products and 50 people | about 5 min |

Set `PYTHONPATH=src` first. The pretrained models are included when you install them with
`uv sync --extra pretrained`; without them the reports contain the other models.

**If the download fails:** open the
[dataset page](https://archive.ics.uci.edu/dataset/502/online+retail+ii), click **Download**, and save
the file as `.cache/stockpilot/raw/online_retail_ii.zip` in your home folder. The command then continues.

## Troubleshooting

| You see | Do this |
|---|---|
| `Cannot connect to the Docker daemon` | Start Docker Desktop and wait until the engine is running. |
| `port is already allocated` | Set another `APP_PORT` or `DB_PORT` in `.env`, then start again. |
| Docker Desktop asks for WSL 2 | Run `wsl --install` in PowerShell as administrator and restart Windows. |
| `setup` stops with exit code 137 | Docker has too little memory. Give it 6 GB in **Settings, Resources**. |
| The page does not load | Wait for `Demo company ready.` The website starts after it. |
| The camera does not start | Allow the camera in the browser, and open the application on `127.0.0.1`. You can also type the code. |
| `password authentication failed` after changing `.env` | The database keeps its first password. Run `docker compose down -v`, which deletes the data. |
| The build stops while downloading | Run the same command again: finished steps are kept. |

## Tests and quality

More than 300 automated tests cover services, pages, API and assistant, with SQLite and PostgreSQL. They
include 10,000 random movements, 1,000 simultaneous sales and examples of the formulas computed by
hand. Browser tests follow the main journeys with all other hosts blocked and check accessibility with
axe. Every push also runs strict type checks, security scans and a start of the whole stack.

## Project structure

```text
src/inventory/     application: models, services, web pages, API, assistant, demo company
src/evaluation/    public-data backtest, order replay and questions of the assistant
src/stockpilot/    settings
frontend/          TypeScript, styles, icons and drawings
tests/             unit, integration, browser and load tests
docs/              architecture, performance, models, security and decisions
scripts/           setup, development, checks and load test
```

## Known limitations

- The demo company, its people and its sales are invented. Its forecasts look good because its demand
  is regular by design; only the public data says something about real demand.
- The public data comes from one shop, and the held-out year was looked at twice.
- StockPilot prepares purchase orders to print or export. It does not send them to suppliers.
- There is one currency and no accounting.
- Forecasts start after eight weeks of movements.

## Credits and license

Code: MIT, see [LICENSE](LICENSE).

- Sales data: Chen, D. (2012). *Online Retail II*. UCI Machine Learning Repository.
  <https://doi.org/10.24432/C5CG6D>, CC BY 4.0. It is downloaded, not included.
- Icons: [Lucide](https://lucide.dev/license) (ISC). Typeface: [IBM Plex](https://github.com/IBM/plex)
  (OFL 1.1). Product drawings: made for this project.
- Models and their licenses: [MODELS.md](docs/MODELS.md).

Made by Halima Elfilali Ech-Chafiq.
