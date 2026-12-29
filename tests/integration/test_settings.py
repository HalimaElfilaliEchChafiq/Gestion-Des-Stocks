"""Production settings, started as a separate process as on a server."""

import os
import string
import subprocess
import sys

import pytest


def check(**environment: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "manage.py", "check", "--deploy", "--fail-level", "WARNING"],
        env=os.environ | {"DJANGO_SETTINGS_MODULE": "stockpilot.settings.prod"} | environment,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.slow
def test_the_deployment_check_has_no_warning() -> None:
    result = check(
        SECRET_KEY=string.ascii_letters + string.digits,
        DATABASE_URL="sqlite://:memory:",
        HTTPS="true",
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.slow
def test_production_refuses_to_start_without_a_secret_key() -> None:
    environment = {"DATABASE_URL": "sqlite://:memory:"}
    result = check(**environment, SECRET_KEY="")
    assert result.returncode != 0
    assert "SECRET_KEY" in result.stderr


@pytest.mark.slow
def test_the_health_check_works_with_another_host_name() -> None:
    code = "from django.conf import settings; print(settings.ALLOWED_HOSTS)"
    result = subprocess.run(  # noqa: S603 - fixed command
        [sys.executable, "manage.py", "shell", "--no-imports", "-c", code],
        env=os.environ
        | {
            "DJANGO_SETTINGS_MODULE": "stockpilot.settings.prod",
            "SECRET_KEY": string.ascii_letters,
            "DATABASE_URL": "sqlite://:memory:",
            "ALLOWED_HOSTS": "stock.example",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert "['stock.example', '127.0.0.1']" in result.stdout, result.stderr
