#!/usr/bin/env bash
# Every check that runs without Docker.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run ruff format --check
uv run ruff check
uv run mypy
for check in no_emoji copy colours contrast tracked; do uv run python "scripts/check_$check.py"; done
(cd frontend && pnpm check)
uv run pytest -n 4 --cov --cov-report=term:skip-covered
