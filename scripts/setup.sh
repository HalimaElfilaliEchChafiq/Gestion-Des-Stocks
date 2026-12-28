#!/usr/bin/env bash
# Install everything and create the demo company in a SQLite file. Needs uv, Node.js 22 and pnpm.
set -euo pipefail
cd "$(dirname "$0")/.."
uv sync --frozen
(cd frontend && pnpm install --frozen-lockfile && pnpm build)
uv run python manage.py migrate --no-input
uv run python manage.py seed_demo --if-empty
echo "Ready. Start the application with scripts/dev.sh"
