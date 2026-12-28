#!/usr/bin/env bash
# Load test in containers, in a database of its own: 10,000 products, 50 people, one minute.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
password=${POSTGRES_PASSWORD:-stockpilot-local}
database="postgres://stockpilot:$password@db:5432/stockpilot_perf"
docker compose up --detach --wait db redis
docker compose exec -T db sh -c 'psql -U stockpilot -tc "SELECT 1 FROM pg_database WHERE datname = '"'stockpilot_perf'"'" | grep -q 1 || createdb -U stockpilot stockpilot_perf'
docker compose run --rm --no-deps -e DATABASE_URL="$database" setup
docker compose build test
docker compose run --rm --no-deps -e DATABASE_URL="$database" -e DJANGO_SETTINGS_MODULE=stockpilot.settings.prod \
  -e SECRET_KEY=only-for-the-load-test -e PYTHONPATH=/app/src:/app test python -m tests.perf.large_catalogue 10000
docker compose run --detach --no-deps --name stockpilot-perf -e DATABASE_URL="$database" \
  -e REDIS_URL=redis://redis:6379/1 -e ALLOWED_HOSTS=stockpilot-perf -e LOG_LEVEL=WARNING web
trap 'docker rm --force stockpilot-perf > /dev/null' EXIT
until docker exec stockpilot-perf python -c "import urllib.request as r; r.urlopen('http://127.0.0.1:8280/health/live/', timeout=2)" 2> /dev/null; do sleep 1; done
docker run --rm --network stockpilot_default -v "$PWD/tests/perf:/perf:ro" \
  -e BASE_URL=http://stockpilot-perf:8280 grafana/k6:2.4.0 run --quiet /perf/load.js
