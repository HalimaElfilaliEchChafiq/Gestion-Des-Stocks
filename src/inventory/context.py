"""Values available in every template."""

from typing import Any

from django.http import HttpRequest


def shell(request: HttpRequest) -> dict[str, Any]:
    """Data of the application frame."""
    return {}
