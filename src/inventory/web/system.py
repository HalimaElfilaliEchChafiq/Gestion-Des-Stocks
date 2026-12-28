"""Health checks, metrics and the component page."""

import hmac
import os

from django.conf import settings
from django.db import connection
from django.db.utils import DatabaseError
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, generate_latest
from prometheus_client.multiprocess import MultiProcessCollector

from inventory.models import Product
from inventory.services.planning import Urgency
from inventory.web.common import AppRequest, page
from inventory.web.forms import SupplierForm


def live(request: HttpRequest) -> HttpResponse:
    """The process answers."""
    return JsonResponse({"status": "ok"})


def ready(request: HttpRequest) -> HttpResponse:
    """The database answers too."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return JsonResponse({"status": "database unavailable"}, status=503)
    return JsonResponse({"status": "ok", "database": connection.vendor})


def metrics(request: HttpRequest) -> HttpResponse:
    """Prometheus metrics, only with the token of the settings."""
    expected = f"Bearer {settings.METRICS_TOKEN}"
    given = request.headers.get("Authorization", "")
    if not settings.METRICS_TOKEN or not hmac.compare_digest(given.encode(), expected.encode()):
        raise Http404
    registry: CollectorRegistry = REGISTRY
    if "PROMETHEUS_MULTIPROC_DIR" in os.environ:
        # The server runs several processes: add up what each of them counted.
        registry = CollectorRegistry()
        MultiProcessCollector(registry)  # type: ignore[no-untyped-call]
    return HttpResponse(generate_latest(registry), content_type=CONTENT_TYPE_LATEST)


@page()
def components(request: AppRequest) -> HttpResponse:
    """Every building block in every state. Only with DEBUG."""
    if not settings.DEBUG:
        raise Http404
    invalid = SupplierForm({"name": "", "code": "ATL", "email": "not an address"})
    invalid.is_valid()
    context = {
        "states": list(Urgency),
        "form": SupplierForm(),
        "invalid": invalid,
        "products": Product.objects.all()[:3],
    }
    return render(request, "system/components.html", context)
