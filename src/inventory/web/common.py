"""Shared by the pages: rights, filters, pages of results, toasts."""

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from functools import wraps
from typing import Any, Concatenate
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.paginator import Page, Paginator
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse, QueryDict
from django.http.response import HttpResponseBase
from django.shortcuts import render, resolve_url

from inventory.models import Warehouse
from inventory.services.permissions import Access, Action

PAGE_SIZES = (25, 50, 100)
UNPROCESSABLE = 422
MAX_ID_DIGITS = 18  # What a database key can hold.


class AppRequest(HttpRequest):
    """Request of a signed-in person."""

    user: User
    access: Access


type View[**P] = Callable[Concatenate[AppRequest, P], HttpResponseBase]


def page[**P](
    action: Action = Action.VIEW,
) -> Callable[[View[P]], Callable[Concatenate[HttpRequest, P], HttpResponseBase]]:
    """Require a signed-in person with this right. Visitors go to the login page, others get 403."""

    def decorate(view: View[P]) -> Callable[Concatenate[HttpRequest, P], HttpResponseBase]:
        @wraps(view)
        def wrapped(request: AppRequest, *args: P.args, **kwargs: P.kwargs) -> HttpResponseBase:
            request.access.require(action)
            return view(request, *args, **kwargs)

        protected = login_required(wrapped)

        def guarded(request: HttpRequest, *args: P.args, **kwargs: P.kwargs) -> HttpResponseBase:
            if is_partial(request) and not request.user.is_authenticated:
                # The session ended: the whole page goes to the login, not only this fragment.
                here = urlsplit(request.headers.get("HX-Current-URL", "")).path
                target = f"{resolve_url(settings.LOGIN_URL)}?{urlencode({'next': here or '/'})}"
                return HttpResponse(status=204, headers={"HX-Redirect": target})
            return protected(request, *args, **kwargs)  # type: ignore[arg-type]

        return wraps(view)(guarded)  # type: ignore[return-value]

    return decorate


def is_partial(request: HttpRequest) -> bool:
    """True when htmx wants a fragment and not a whole page."""
    return "HX-Request" in request.headers and "HX-Boosted" not in request.headers


def paginate[M: Any](
    request: HttpRequest, rows: QuerySet[M] | Sequence[M], size: int = PAGE_SIZES[0]
) -> Page[M]:
    """Page chosen in the address, with a page size from the allowed list."""
    wanted = request.GET.get("size", "")
    if wanted.isdecimal() and int(wanted) in PAGE_SIZES:
        size = int(wanted)
    return Paginator(rows, size).get_page(request.GET.get("page"))


def chosen_warehouse(params: QueryDict, warehouses: Sequence[Warehouse]) -> Warehouse | None:
    """Warehouse named by its code in the address, or None for all."""
    return next((w for w in warehouses if w.code == params.get("warehouse")), None)


def active_warehouses() -> list[Warehouse]:
    """Warehouses in use."""
    return list(Warehouse.objects.filter(is_active=True))


def as_date(text: str) -> date | None:
    """Date of a filter in the address, or None when it is empty or wrong."""
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def as_id(text: str) -> int | None:
    """Key of a filter in the address, or None when it is empty, wrong or impossible."""
    return int(text) if text.isdecimal() and len(text) <= MAX_ID_DIGITS else None


def messages_of(error: ValidationError) -> str:
    """Text of a validation error."""
    return " ".join(error.messages)


def toast(response: HttpResponse, text: str, *events: str) -> HttpResponse:
    """Show a short message and tell the page which data changed."""
    response["HX-Trigger"] = json.dumps(
        {"toast": {"text": text, "kind": "success"}} | dict.fromkeys(events, True)
    )
    return response


def dialog(
    request: HttpRequest, template: str, context: Mapping[str, Any], *, invalid: bool = False
) -> HttpResponse:
    """Form inside the dialog. An invalid form is sent back with status 422."""
    return render(request, template, dict(context), status=UNPROCESSABLE if invalid else 200)
