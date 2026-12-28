# 3. Huey for background jobs

Date: 2026-12-28. Status: accepted.

## Context

The analysis of all products takes about half a minute. It runs every night and when a manager asks
for it, and it must not block a page. Developers use Windows; the Docker stack uses Linux.

## Options

| Option | For | Against |
|---|---|---|
| Celery with Redis | The most used, many features | No official support for Windows, a broker is always needed, one more process for the schedule |
| Django-Q2 | Works with the database only | A cluster of several processes for two small jobs |
| Huey | One process for jobs and schedule, runs on Windows, Redis or a SQLite file as queue | Smaller ecosystem |

## Decision

Huey. Two jobs do not need more. With `REDIS_URL` the queue is Redis; without it, a SQLite file, so
the version without Docker needs no other service.

## Consequences

- `manage.py run_huey` starts the worker. The nightly job runs at 02:15.
- A lock prevents two analyses at the same time.
- The worker runs one job at a time and uses `FORECAST_PROCESSES` processes for the statistical models.
