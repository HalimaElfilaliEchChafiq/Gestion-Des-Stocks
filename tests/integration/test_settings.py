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
        SECRET_KEY=string.ascii_letters + string.digits, DATABASE_URL="sqlite://:memory:"
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.slow
def test_production_refuses_to_start_without_a_secret_key() -> None:
    environment = {"DATABASE_URL": "sqlite://:memory:"}
    result = check(**environment, SECRET_KEY="")
    assert result.returncode != 0
    assert "SECRET_KEY" in result.stderr
