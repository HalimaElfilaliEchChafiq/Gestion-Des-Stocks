"""Values available in every template."""

from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.http import HttpRequest


@dataclass(frozen=True, slots=True)
class Link:
    """One entry of the main navigation."""

    label: str
    url_name: str
    icon: str
    # View names that belong to this entry.
    prefix: str
    right: str = ""


NAVIGATION: tuple[tuple[str, tuple[Link, ...]], ...] = (
    (
        "",
        (
            Link("Overview", "dashboard", "layout-dashboard", "dashboard"),
            Link("Products", "product_list", "package", "product"),
            Link("Movements", "movement_list", "arrow-left-right", "movement"),
            Link("Scan", "scan", "scan-barcode", "scan", "moves_stock"),
        ),
    ),
    (
        "Planning",
        (
            Link("Replenishment", "replenishment", "clipboard-list", "replenishment"),
            Link("Purchase orders", "order_list", "truck", "order"),
            Link("Analysis", "insights", "grid-3x3", "insights"),
        ),
    ),
    (
        "Data",
        (
            Link("Import", "import_list", "file-up", "import", "imports"),
            Link("Labels", "labels", "tag", "labels"),
            Link("Catalogue setup", "setup", "sliders-horizontal", "setup"),
            Link("People", "people", "users", "people", "manages_people"),
            Link("Audit log", "audit", "history", "audit", "reads_audit"),
        ),
    ),
)


def shell(request: HttpRequest) -> dict[str, Any]:
    """Data of the application frame."""
    common = {"company": settings.COMPANY_NAME, "currency": settings.CURRENCY}
    access = getattr(request, "access", None)
    if access is None or not request.user.is_authenticated:
        return common
    view = request.resolver_match.url_name if request.resolver_match else ""
    groups = [
        (title, [link for link in links if not link.right or getattr(access, link.right)])
        for title, links in NAVIGATION
    ]
    return common | {
        "access": access,
        "navigation": [(title, links) for title, links in groups if links],
        "current_view": view or "",
    }
