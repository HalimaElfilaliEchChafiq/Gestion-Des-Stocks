# Contributing

## Set up

Install [uv](https://docs.astral.sh/uv/getting-started/installation/),
[Node.js 22 or later](https://nodejs.org/en/download) and [pnpm](https://pnpm.io/installation). Then:

| | Windows PowerShell | macOS and Linux |
|---|---|---|
| Install and create the demo company | `./scripts/setup.ps1` | `./scripts/setup.sh` |
| Start the application and the worker | `./scripts/dev.ps1` | `./scripts/dev.sh` |
| Run every check | `./scripts/test.ps1` | `./scripts/test.sh` |

Install the commit hooks once with `uv run pre-commit install --hook-type pre-commit --hook-type
commit-msg`.

## Rules

- Stock changes only through `inventory/services/stock.py`. A view that writes a level is a bug.
- Rules live in `services/`. Views, API and assistant call them.
- Every fix comes with a test that fails without it.
- Colours and sizes come from `frontend/src/tokens.css`. `scripts/check_colours.py` finds others.
- Text in the application says what happened and what to do next, in plain English.
- Commits follow [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/).

## Tests

    uv run pytest                                             # unit and integration, SQLite
    docker compose run --rm test                              # the same with PostgreSQL
    uv run playwright install chromium                        # once
    uv run pytest tests/e2e --base-url http://127.0.0.1:8280  # browser, needs a running stack
    ./scripts/bench.sh                                        # load test, about five minutes

Write a decision record in `docs/adr/` when you add a library, a service or a data format.
