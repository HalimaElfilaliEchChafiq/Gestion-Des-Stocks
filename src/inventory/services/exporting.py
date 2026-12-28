"""Exports to CSV and Excel."""

import csv
import io
from collections.abc import Iterable, Iterator, Sequence
from decimal import Decimal
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from inventory.models import Product, StockMovement, Warehouse

HEADER_FILL = "14363B"
MAX_WIDTH = 48
MONEY_FORMAT = "#,##0.00"
RISKY_STARTS = ("=", "+", "-", "@", "\t", "\r")

PRODUCT_COLUMNS = (
    "sku",
    "name",
    "category",
    "supplier",
    "unit_cost",
    "sale_price",
    "barcode",
    "quantity",
    "lead_time_days",
    "min_order_qty",
    "pack_size",
)


def safe_cell(value: Any) -> Any:
    """Stop a text such as `=HYPERLINK(...)` from being executed by a spreadsheet program."""
    if isinstance(value, str) and value.startswith(RISKY_STARTS):
        return f"'{value}"
    return value


def product_columns(warehouses: Sequence[Warehouse]) -> tuple[str, ...]:
    """Columns of the import, then one column with the stock of each warehouse."""
    return (*PRODUCT_COLUMNS, *(f"stock_{w.code.lower()}" for w in warehouses))


def product_rows(
    products: Iterable[Product], warehouses: Sequence[Warehouse], chosen: Warehouse | None = None
) -> Iterator[tuple[Any, ...]]:
    """Rows that the import accepts unchanged.

    The import counts `quantity` in one warehouse. The column therefore stays empty, which means "do
    not touch the stock", unless one warehouse is chosen or there is only one.
    """
    if chosen is None and len(warehouses) == 1:
        chosen = warehouses[0]
    for p in products:
        levels = {level.warehouse_id: level.quantity for level in p.levels.all()}
        yield (
            p.sku,
            p.name,
            p.category.name,
            p.supplier.name,
            p.unit_cost,
            p.sale_price,
            p.barcode,
            levels.get(chosen.pk, 0) if chosen else None,
            p.lead_time_days,
            p.min_order_qty,
            p.pack_size,
            *(levels.get(w.pk, 0) for w in warehouses),
        )


MOVEMENT_COLUMNS = (
    "time",
    "sku",
    "product",
    "warehouse",
    "kind",
    "quantity",
    "balance",
    "person",
    "reason",
    "reference",
)


def movement_rows(movements: Iterable[StockMovement]) -> Iterator[tuple[Any, ...]]:
    """Ledger lines for the export."""
    for m in movements:
        yield (
            m.occurred_at.isoformat(timespec="seconds"),
            m.product.sku,
            m.product.name,
            m.warehouse.name,
            m.get_kind_display(),
            m.quantity,
            m.balance_after,
            m.recorded_by.get_full_name() or m.recorded_by.username,
            m.reason,
            m.reference,
        )


def as_csv(columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> Iterator[str]:
    """CSV text, line by line, with a byte-order mark so that Excel reads accents correctly."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    buffer.write("\ufeff")
    writer.writerow(columns)
    yield buffer.getvalue()
    for row in rows:
        buffer.seek(0)
        buffer.truncate()
        writer.writerow([safe_cell(value) for value in row])
        yield buffer.getvalue()


def as_xlsx(title: str, columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> bytes:
    """Workbook with a frozen header, filters, number formats and readable column widths."""
    book = Workbook()
    sheet = book.active
    sheet.title = title
    sheet.append([name.replace("_", " ") for name in columns])
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", start_color=HEADER_FILL)
        cell.alignment = Alignment(vertical="center")
    widths = [len(name) for name in columns]
    line = Border(bottom=Side(style="hair", color="C9D2D0"))
    for values in rows:
        sheet.append([safe_cell(value) for value in values])
        for index, cell in enumerate(sheet[sheet.max_row]):
            cell.border = line
            if isinstance(cell.value, Decimal):
                cell.number_format = MONEY_FORMAT
            widths[index] = max(
                widths[index], len(str(cell.value if cell.value is not None else ""))
            )
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = min(width + 3, MAX_WIDTH)
    sheet.row_dimensions[1].height = 22
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = sheet.dimensions
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()
