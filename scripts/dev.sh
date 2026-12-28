#!/usr/bin/env bash
# Development server on http://127.0.0.1:8280 with the background worker.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run python manage.py run_huey &
trap 'kill $!' EXIT
uv run python manage.py runserver 127.0.0.1:8280
