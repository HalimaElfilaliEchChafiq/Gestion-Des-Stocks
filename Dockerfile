# syntax=docker/dockerfile:1.10
# One image for the website, the setup job and the worker.
#   runtime  processor only, runs everywhere
#   tools    adds the test and development packages
#   gpu      the same with PyTorch, for the optional pretrained forecasting model

FROM node:24-trixie-slim@sha256:fc3d17e5f2086c620cceb5410af6a7b1e44e6e3079865fbd991101784c896fe6 AS frontend
WORKDIR /build/frontend
RUN npm install --global pnpm@11.13.1
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
COPY src/inventory/ /build/src/inventory/
RUN pnpm build

FROM ghcr.io/astral-sh/uv:0.13.7-python3.12-trixie-slim@sha256:d4a752dd52f42e0c508bb0b6a912f15922bb32e42f66af30671c3fdc0d759f21 AS packages
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-default-groups

FROM packages AS packages-gpu
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-default-groups --extra pretrained

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS base
RUN apt-get update \
  && apt-get install --yes --no-install-recommends libgomp1 \
  && rm -rf /var/lib/apt/lists/* \
  && useradd --create-home --uid 10001 stockpilot \
  && install --directory --owner=stockpilot /app /app/media /app/var /models
WORKDIR /app
ENV PATH=/app/.venv/bin:$PATH \
  PYTHONUNBUFFERED=1 \
  PYTHONDONTWRITEBYTECODE=1 \
  PYTHONPATH=/app/src \
  HF_HOME=/models \
  DJANGO_SETTINGS_MODULE=stockpilot.settings.prod
COPY manage.py ./
COPY src/ src/
COPY --from=frontend /build/src/inventory/static/app/ src/inventory/static/app/
EXPOSE 8280

# Tests and development server.
FROM packages AS packages-tools
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen

FROM base AS tools
COPY --from=packages-tools /app/.venv /app/.venv
COPY pyproject.toml ./
COPY tests/ tests/
USER 10001
CMD ["python", "-m", "pytest"]

FROM base AS gpu
COPY --from=packages-gpu /app/.venv /app/.venv
USER 10001
CMD ["python", "manage.py", "run_huey"]

FROM base AS runtime
COPY --from=packages /app/.venv /app/.venv
RUN SECRET_KEY=only-used-to-collect-static-files python manage.py collectstatic --no-input
USER 10001
HEALTHCHECK --interval=10s --timeout=4s --start-period=20s --retries=6 \
  CMD ["python", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:8280/health/ready/', timeout=3)"]
CMD ["gunicorn", "stockpilot.wsgi", "--bind=0.0.0.0:8280", "--workers=4", "--threads=2", "--worker-tmp-dir=/dev/shm", "--access-logfile=-"]
