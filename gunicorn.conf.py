"""Production server."""

import os
import tempfile
from typing import Any

from prometheus_client import multiprocess

bind = "0.0.0.0:8280"
workers = 4
threads = 2
worker_tmp_dir = "/dev/shm"  # noqa: S108 - in memory, as the documentation of Gunicorn advises
accesslog = "-"

# Each worker process counts in a file of its own; /metrics adds them up.
os.environ.setdefault("PROMETHEUS_MULTIPROC_DIR", tempfile.mkdtemp(prefix="metrics-"))


def child_exit(server: Any, worker: Any) -> None:
    """Forget the gauges of a worker that stopped."""
    multiprocess.mark_process_dead(worker.pid)
