"""Error pages. Each one says what happened and what to do next."""

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render


def _page(request: HttpRequest, status: int, title: str, text: str) -> HttpResponse:
    user = getattr(request, "user", None)
    # Visitors see the message without the navigation, which needs a person.
    frame = "app.html" if user is not None and user.is_authenticated else "errors/_plain.html"
    context = {"status": status, "title": title, "text": text, "frame": frame}
    return render(request, "errors/error.html", context, status=status)


def forbidden(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    """403: signed in, but the role does not allow it."""
    reason = str(exception or "") or "Your role does not allow this."
    return _page(
        request, 403, "You cannot open this page", f"{reason} Ask an administrator to change it."
    )


def not_found(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    """404."""
    return _page(
        request, 404, "Nothing at this address", "The item was removed or the link is incomplete."
    )


def server_error(request: HttpRequest) -> HttpResponse:
    """500: no context processors, because the database may be the problem."""
    return HttpResponse(
        "<!doctype html><html lang=en><title>Something failed</title><h1>Something failed</h1>"
        "<p>The problem was logged. Go back and try again.</p><a href='/'>Dashboard</a></html>",
        status=500,
    )
