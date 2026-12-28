"""Background jobs, executed by the worker (`manage.py run_huey`)."""

from huey import crontab
from huey.contrib.djhuey import db_periodic_task, db_task, lock_task

from inventory.services import analysis


@db_periodic_task(crontab(hour="2", minute="15"))
@lock_task("analysis")
def nightly_analysis() -> None:
    """Refresh forecasts, classes and flags every night."""
    analysis.run()


@db_task()
@lock_task("analysis")
def refresh_analysis() -> None:
    """Same job, started from the screen."""
    analysis.run()
