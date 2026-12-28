"""Results of the command palette."""

from typing import Any

from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import render

from inventory.context import NAVIGATION
from inventory.models import Product, PurchaseOrder
from inventory.web.common import AppRequest, page

SHOWN = 7


@page()
def palette(request: AppRequest) -> HttpResponse:
    """Pages, products and orders that match the typed words."""
    text = request.GET.get("q", "").strip()
    links = [
        link
        for _, group in NAVIGATION
        for link in group
        if (not link.right or getattr(request.access, link.right))
        and text.casefold() in link.label.casefold()
    ]
    context: dict[str, Any] = {"text": text, "pages": links}
    if text:
        query = Q()
        for word in text.split()[:6]:
            query &= Q(name__icontains=word) | Q(sku__icontains=word) | Q(barcode__startswith=word)
        context |= {
            "products": Product.objects.filter(query, is_active=True).annotate(
                stock_total=Sum("levels__quantity")
            )[:SHOWN],
            "orders": PurchaseOrder.objects.filter(number__icontains=text).select_related(
                "supplier"
            )[:3],
        }
    return render(request, "ui/_palette.html", context)
