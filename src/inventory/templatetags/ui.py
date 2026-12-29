"""Template helpers: icons, numbers, dates, links."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django import forms, template
from django.conf import settings
from django.forms.boundfield import BoundField
from django.template.context import RequestContext
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import SafeString

from inventory.models import Product, PurchaseOrder, StockMovement
from inventory.services.planning import Advice, Urgency

register = template.Library()

MINUTE, HOUR, DAY = 60, 3600, 86400
THOUSAND = 1000
ISO_DATE = 10  # characters
TEXT_COLUMNS = {
    "sku", "product", "warehouse", "supplier", "category", "status", "expected", "order number",
    "time", "kind", "person", "reason", "runs out on", "class", "email",
}  # fmt: skip
PILLS: dict[str, tuple[str, str]] = {
    Urgency.OUT: ("danger", "Out of stock"),
    Urgency.ORDER_NOW: ("warning", "Order today"),
    Urgency.SOON: ("info", "Order soon"),
    Urgency.HEALTHY: ("plain", "Healthy"),
    Urgency.EXCESS: ("neutral", "Too much stock"),
    Urgency.NO_DEMAND: ("neutral", "No demand"),
    PurchaseOrder.Status.DRAFT: ("neutral", "Draft"),
    PurchaseOrder.Status.SENT: ("info", "Sent"),
    PurchaseOrder.Status.PARTIAL: ("warning", "Partially received"),
    PurchaseOrder.Status.RECEIVED: ("success", "Received"),
    PurchaseOrder.Status.CANCELLED: ("neutral", "Cancelled"),
}
MOVEMENT_ICONS = {
    StockMovement.Kind.RECEIPT: "package-plus",
    StockMovement.Kind.SALE: "shopping-cart",
    StockMovement.Kind.ISSUE: "wrench",
    StockMovement.Kind.TRANSFER_IN: "arrow-down-left",
    StockMovement.Kind.TRANSFER_OUT: "arrow-up-right",
    StockMovement.Kind.ADJUSTMENT: "scale",
    StockMovement.Kind.RETURN: "undo-2",
}


@register.simple_tag
def icon(name: str, css: str = "") -> SafeString:
    """Icon from the Lucide set. It is decoration, so screen readers skip it."""
    return format_html(
        '<svg class="icon {}" aria-hidden="true"><use href="{}#{}"></use></svg>',
        css,
        static("app/icons.svg"),
        name,
    )


@register.simple_tag
def movement_icon(kind: str) -> SafeString:
    """Icon of a movement kind."""
    return icon(MOVEMENT_ICONS[StockMovement.Kind(kind)])


@register.simple_tag
def pill(state: str) -> SafeString:
    """Coloured state. The text carries the meaning, the colour only helps."""
    tone, text = PILLS[state]
    return format_html('<span class="pill pill-{}">{}</span>', tone, text)


@register.simple_tag
def picture(product: Product, size: int = 40) -> SafeString:
    """Photo or drawing of the product. The name is always next to it, so the text is empty."""
    if product.photo:
        source = reverse("product_photo", args=[product.pk])
    else:
        source = f"{static('app/products.svg')}#{product.picture or 'box'}"
        return format_html(
            '<svg class="picture" width="{0}" height="{0}" aria-hidden="true">'
            '<use href="{1}"></use></svg>',
            size,
            source,
        )
    return format_html(
        '<img class="picture" src="{0}" alt="" width="{1}" height="{1}" loading="lazy">',
        source,
        size,
    )


@register.filter
def qty(value: float | None) -> str:
    """1234 becomes 1,234. A missing value becomes a dash."""
    return "–" if value is None else f"{value:,.0f}"


@register.filter
def day_count(value: float | None) -> str:
    """1 day, 12 days."""
    if value is None:
        return "–"
    return "1 day" if round(value) == 1 else f"{value:,.0f} days"


@register.filter
def signed(value: int) -> str:
    """+20 or −3, with a real minus sign."""
    return f"+{value:,}" if value > 0 else f"\u2212{abs(value):,}"


@register.filter
def absolute(value: int) -> int:
    """Without the sign."""
    return abs(value)


@register.filter
def money(value: Decimal | float | None) -> str:
    """1234.5 becomes 1,234.50."""
    return "–" if value is None else f"{value:,.2f}"


@register.filter
def money_round(value: Decimal | float | None) -> str:
    """1234.5 becomes 1,234 MAD: for totals."""
    return "–" if value is None else f"{value:,.0f} {settings.CURRENCY}"


@register.filter
def one_decimal(value: float | None) -> str:
    """One digit after the point."""
    return "–" if value is None else f"{value:,.1f}"


@register.filter
def percent(value: float | None) -> str:
    """0.873 becomes 87%."""
    return "–" if value is None else f"{value:.0%}"


@register.filter
def gain(value: float | None) -> str:
    """0.12 becomes 12% smaller, -0.07 becomes 7% larger."""
    if value is None:
        return "–"
    if value < -1:
        return f"{1 - value:.1f} times as large"
    return f"{abs(value):.0%} {'smaller' if value >= 0 else 'larger'}"


@register.filter
def safety_margin(advice: Advice) -> float:
    """What the reorder point keeps above the expected demand, so that the sum adds up."""
    return advice.reorder_point - round(advice.lead_demand, 1)


@register.filter
def day(value: date | datetime | None) -> str:
    """5 Jan 2027."""
    if value is None:
        return "–"
    if isinstance(value, datetime):
        value = timezone.localtime(value)
    return f"{value.day} {value:%b %Y}"


@register.filter
def short_day(value: date | None) -> str:
    """Tue 5 Jan."""
    return "–" if value is None else f"{value:%a} {value.day} {value:%b}"


@register.filter
def moment(value: datetime | None) -> str:
    """5 Jan, 14:05, with the year when it is not this one."""
    if value is None:
        return "–"
    local = timezone.localtime(value)
    year = "" if local.year == timezone.localdate().year else f" {local.year}"
    return f"{local.day} {local:%b}{year}, {local:%H:%M}"


@register.filter
def ago(value: datetime | None) -> str:
    """12 min ago, 3 h ago, or the date."""
    if value is None:
        return "never"
    seconds = (timezone.now() - value).total_seconds()
    if seconds < MINUTE:
        return "just now"
    if seconds < HOUR:
        return f"{seconds // MINUTE:.0f} min ago"
    if seconds < DAY:
        return f"{seconds // HOUR:.0f} h ago"
    return day(value)


@register.filter
def in_days(value: date | None) -> str:
    """Today, tomorrow, in 5 days, 3 days ago."""
    if value is None:
        return "–"
    days = (value - timezone.localdate()).days
    match days:
        case 0:
            return "today"
        case 1:
            return "tomorrow"
        case -1:
            return "yesterday"
    return f"in {days} days" if days > 0 else f"{-days} days ago"


@register.filter
def due(value: date | None) -> str:
    """In 5 days, or 3 days late: for a delivery that has not arrived."""
    days = (timezone.localdate() - value).days if value else 0
    if days <= 0:
        return in_days(value)
    return "1 day late" if days == 1 else f"{days} days late"


@register.filter
def person(user: Any) -> str:
    """Full name, or the user name when there is none."""
    return "System" if user is None else user.get_full_name() or user.username


@register.filter
def initials(user: Any) -> str:
    """Two letters."""
    return "".join(word[0] for word in person(user).split()[:2]).upper()


@register.filter
def lookup(mapping: dict[Any, Any], key: Any) -> Any:
    """Value of a key that is itself a variable."""
    return mapping.get(key)


@register.filter
def matrix_heads(letters: list[str]) -> list[tuple[str, str]]:
    """Meaning of the XYZ letters."""
    meaning = {"X": "regular demand", "Y": "variable demand", "Z": "irregular demand"}
    return [(letter, meaning[letter]) for letter in letters]


def _as_day(text: str) -> str:
    """Write an ISO date like every other date on the screen."""
    try:
        return day(date.fromisoformat(text)) if len(text) == ISO_DATE else text
    except ValueError:
        return text


@register.filter
def change_text(change: Any) -> str:
    """Old and new value of an audited field."""
    if not isinstance(change, list):
        return _as_day(str(change))
    before, after = ("empty" if value in {None, ""} else _as_day(str(value)) for value in change)
    return f"{before} \u2192 {after}"


@register.filter
def spoken(name: str) -> str:
    """`unit_cost` becomes unit cost."""
    return name.replace("_", " ")


@register.filter
def is_numeric_column(name: str) -> bool:
    """Columns of the assistant that hold numbers."""
    return name not in TEXT_COLUMNS


NEAR_DAYS = 180  # Closer than this, the year says nothing.


@register.filter
def cell(value: Any) -> str:
    """Value of the assistant table: numbers with separators, dates as words."""
    if value is None or value == "":
        return "–"
    if isinstance(value, float):
        return f"{value:,.0f}" if abs(value) >= THOUSAND else f"{value:,.1f}"
    if isinstance(value, int):
        return f"{value:,}"
    try:
        shown = date.fromisoformat(value)
    except ValueError:
        return str(value)
    is_near = abs((shown - timezone.localdate()).days) < NEAR_DAYS
    return f"{shown.day} {shown:%b}" if is_near else day(shown)


@register.filter
def belongs_to(view: str, prefix: str) -> bool:
    """True when the current view is part of a navigation entry."""
    return view == prefix or view.startswith(f"{prefix}_")


@register.simple_tag(takes_context=True)
def qs(context: RequestContext, **changes: Any) -> str:
    """Current address parameters with some of them replaced. An empty value removes one."""
    request = context.request
    params = request.GET.copy() if request else None
    if params is None:
        return "?"
    if "page" not in changes:
        params.pop("page", None)
    for name, value in changes.items():
        if value in {None, ""}:
            params.pop(name, None)
        else:
            params[name] = str(value)
    return f"?{params.urlencode()}"


@register.inclusion_tag("ui/sort.html", takes_context=True)
def sortable(context: RequestContext, label: str, name: str) -> dict[str, Any]:
    """Column title that sorts the table."""
    request = context.request
    current = (request.GET.get("sort", "") if request else "") or str(context.get("sort", ""))
    descending = current == f"-{name}"
    active = descending or current == name
    target = name if descending or not active else f"-{name}"
    return {
        "label": label,
        "href": qs(context, sort=target),
        "active": active,
        "descending": descending,
    }


# Fields that hold a code: no spelling check and no filled-in suggestion.
CODES = {"sku", "barcode", "code", "reference", "username"}


@register.inclusion_tag("ui/field.html")
def field(bound: BoundField, hint: str = "") -> dict[str, Any]:
    """Label, control, help and errors of one form field."""
    widget = bound.field.widget
    kind = "check" if isinstance(widget, forms.CheckboxInput) else "plain"
    if isinstance(widget, forms.CheckboxSelectMultiple):
        kind = "checks"
    attributes: dict[str, Any] = {"class": "" if kind != "plain" else "input"}
    if bound.name in CODES:
        attributes["spellcheck"] = "false"
        if "autocomplete" not in widget.attrs:
            attributes["autocomplete"] = "off"
    if bound.errors:
        attributes["aria-invalid"] = "true"
    described = [f"{bound.id_for_label}-help"] if bound.help_text else []
    if bound.errors:
        described.append(f"{bound.id_for_label}-error")
    if described:
        attributes["aria-describedby"] = " ".join(described)
    return {
        "field": bound,
        "control": bound.as_widget(attrs=attributes),
        "kind": kind,
        "hint": hint or bound.help_text,
        "optional": not bound.field.required and kind == "plain",
    }
