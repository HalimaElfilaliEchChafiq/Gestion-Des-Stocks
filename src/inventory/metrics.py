"""Prometheus metrics."""

from prometheus_client import Counter, Histogram

REQUEST_SECONDS = Histogram(
    "stockpilot_request_seconds", "Time to answer a request", ["route", "method", "status"]
)
MOVEMENTS = Counter("stockpilot_movements_total", "Movements added to the ledger", ["kind"])
REFUSED_MOVEMENTS = Counter(
    "stockpilot_refused_movements_total", "Movements refused because stock was too low", ["kind"]
)
