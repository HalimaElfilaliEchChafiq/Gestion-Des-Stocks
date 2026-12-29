"""Background jobs, executed by the worker (`manage.py run_huey`)."""

from huey import crontab
from huey.contrib.djhuey import db_periodic_task, db_task, lock_task

from inventory.services import analysis

# The first run may download a pretrained model, so a lost connection is worth another try.
RETRIES = 2
RETRY_DELAY = 300  # seconds


@db_periodic_task(crontab(hour="2", minute="15"), retries=RETRIES, retry_delay=RETRY_DELAY)
@lock_task("analysis")
def nightly_analysis() -> None:
    """Refresh forecasts, classes and flags every night."""
    analysis.run()


@db_task()
@lock_task("analysis")
def refresh_analysis() -> None:
    """Same job, started from the screen."""
    analysis.run()
