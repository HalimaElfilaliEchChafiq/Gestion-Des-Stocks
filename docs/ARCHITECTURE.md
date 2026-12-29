# Architecture

StockPilot is one Django application with a background worker, a PostgreSQL database and a Redis
queue. The picture shows the parts; the two diagrams below give the same content in the C4 style.

![Components of StockPilot and the path of a movement](images/architecture.png)

## Who uses it

```mermaid
flowchart LR
  team([Warehouse team]) -->|scan, sell, receive| sp[StockPilot]
  manager([Manager]) -->|plans, orders| sp
  sp -->|printed or exported purchase order| supplier([Supplier])
  other([Other software]) <-->|REST API, tokens| sp
```

## Containers

```mermaid
flowchart LR
  browser[Browser<br/>HTMX, Alpine.js, ECharts] -->|HTTPS| web
  client[API client] -->|JSON, token| web
  subgraph stack [Docker Compose]
    web[Web<br/>Django, Gunicorn] -->|SQL| db[(PostgreSQL)]
    web -->|enqueue| redis[(Redis)]
    redis -->|jobs| worker[Worker<br/>Huey]
    worker -->|SQL| db
    web -.->|optional| ollama[Ollama<br/>Gemma 4 E4B]
  end
```

| Container | Runs | Keeps |
|---|---|---|
| `web` | Pages, REST API, assistant, import and export | Nothing: it can be restarted at any moment |
| `worker` | Nightly analysis at 02:15, or when a manager asks for it | Nothing |
| `db` | PostgreSQL 17 | Everything, including the ledger |
| `redis` | Queue of jobs, cache, counters of failed sign-ins | Nothing that matters after a restart |
| `setup` | Creates the tables and the demo company, then stops | |
| `ollama` | Language model, only with the `assistant` profile or the graphics card file | The downloaded model |

## Code

```text
src/stockpilot/          settings (base, dev, prod, test), addresses, WSGI
src/inventory/
  models/                catalogue, stock, purchasing, analytics, operations
  services/              all rules, without any knowledge of web pages
    stock.py             the only module that writes stock
    purchasing.py        life of a purchase order
    forecasting.py       forecasts and their backtest, on plain tables
    planning.py          safety stock, reorder point, order size, ABC/XYZ: pure functions
    analysis.py          nightly job and the questions the screens ask
    importing.py         check a file, then apply it as a whole
    permissions.py       roles and rights
  web/                   one module per area; views call services
  api/                   REST API with the same services and rights
  assistant/             functions, providers, matcher, checks of the answer
src/evaluation/          public-data backtest, order replay, questions of the assistant
frontend/                TypeScript, styles, icons and product drawings, bundled by esbuild
```

Views, API and assistant are three doors to the same services, so a rule exists once.

## One movement, step by step

1. The browser sends the form with a request key created together with the form.
2. `services/permissions.py` checks the role and the warehouse.
3. `services/stock.py` opens a transaction and stores the request key. If the key exists, the first
   result is returned and nothing else happens.
4. It locks the stock level of this product and warehouse with `SELECT ... FOR UPDATE`. A second
   person who sells the same product waits here for a few milliseconds.
5. It checks that enough pieces are left, adds one line to the ledger with the new balance, and saves
   the level.
6. The database checks again: a level below zero and any change of an old line are refused.

## Nightly analysis

1. Read the ledger and build the daily demand per product and warehouse. Days with an empty shelf
   count as unknown, not as zero demand.
2. Cap unusual quantities and flag the movements behind them.
3. Forecast nine weeks, and predict the last weeks again to measure the error.
4. Save forecasts, classes and flags in one transaction, so that a page never mixes two runs.

The advice itself is computed when a page asks for it, from the latest forecast and the current stock.
A sale recorded now changes the advice now.

## Decisions

| | |
|---|---|
| [0001](adr/0001-server-rendered-django.md) | Django with server-rendered pages |
| [0002](adr/0002-append-only-ledger.md) | Stock is the sum of an append-only ledger |
| [0003](adr/0003-background-jobs.md) | Huey for background jobs |
| [0004](adr/0004-forecasting-model.md) | How demand is forecast |
| [0005](adr/0005-service-level-by-cost.md) | Safety stock balanced by cost |
| [0006](adr/0006-assistant-without-sql.md) | The assistant chooses functions and never writes SQL |
| [0007](adr/0007-api.md) | Django Ninja for the REST API |
