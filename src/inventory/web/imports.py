"""Import in two steps: check, then confirm."""

from collections import Counter

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from inventory.models import ImportBatch
from inventory.services import exporting, importing
from inventory.services.permissions import Action
from inventory.web.common import UNPROCESSABLE, AppRequest, messages_of, page, paginate
from inventory.web.forms import ImportForm

COLUMN_HELP = {
    "sku": "Your own number of the product, for example BRG-1204",
    "name": "Name of the product",
    "category": "Name of a category that exists",
    "supplier": "Name of a supplier that exists",
    "unit_cost": "Cost of one piece, 12.50",
    "sale_price": "Price of one piece, 19.90",
    "barcode": "Number under the bars. The SKU is used when it is empty",
    "quantity": "Pieces counted in the chosen warehouse. Empty: the stock stays as it is",
    "lead_time_days": "Days until a delivery. Empty: the days of the supplier",
    "min_order_qty": "Smallest order",
    "pack_size": "Pieces in one pack",
}


@page(Action.IMPORT)
def import_list(request: AppRequest) -> HttpResponse:
    """Upload form and earlier files."""
    form = ImportForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            batch = importing.preview(
                form.cleaned_data["file"], form.cleaned_data["warehouse"], request.user
            )
        except ValidationError as error:
            form.add_error("file", error)
        else:
            return redirect("import_detail", pk=batch.pk)
    context = {
        "form": form,
        "batches": ImportBatch.objects.select_related("uploaded_by", "warehouse")[:12],
        "columns": [
            (name, COLUMN_HELP[name], name in importing.REQUIRED)
            for name in exporting.PRODUCT_COLUMNS
        ],
    }
    status = UNPROCESSABLE if request.method == "POST" else 200
    return render(request, "imports/list.html", context, status=status)


@page(Action.IMPORT)
def detail(request: AppRequest, pk: int) -> HttpResponse:
    """Every row with its problems, before and after the confirmation."""
    batch = get_object_or_404(ImportBatch.objects.select_related("uploaded_by", "warehouse"), pk=pk)
    if request.method == "POST":
        if "discard" in request.POST:
            importing.discard(batch)
            messages.info(request, "Nothing was imported.")
            return redirect("import_list")
        try:
            done = importing.apply(batch, request.user)
        except ValidationError as error:
            messages.error(request, messages_of(error))
        else:
            messages.success(
                request, "Imported: " + ", ".join(f"{n} {name}" for name, n in done.items()) + "."
            )
        return redirect("import_detail", pk=batch.pk)
    counts = Counter("error" if row["errors"] else row["action"] for row in batch.rows)
    # Rows with a problem come first: they are the reason to look at this page.
    rows = sorted(batch.rows, key=lambda row: (not row["errors"], row["line"]))
    context = {
        "batch": batch,
        "counts": counts,
        "valid": len(batch.rows) - counts["error"],
        "results": paginate(request, rows, 50),
        "earlier": importing.previous_application(batch)
        if batch.status == ImportBatch.Status.PREVIEW
        else None,
    }
    return render(request, "imports/detail.html", context)


@page(Action.IMPORT)
def template_file(request: AppRequest) -> HttpResponse:
    """Empty file with the right columns."""
    response = HttpResponse(
        "".join(exporting.as_csv(exporting.PRODUCT_COLUMNS, [])),
        content_type="text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = 'attachment; filename="stockpilot-import.csv"'
    return response
