"""Exports to CSV and Excel."""

import csv
import io
from collections.abc import Iterable, Iterator, Sequence
from decimal import Decimal
from itertools import chain, islice
from typing import Any

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from inventory.models import Product, StockMovement, Warehouse

HEADER_FILL = "14363B"
MAX_WIDTH = 48
WIDTH_SAMPLE = 500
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
    if not isinstance(value, str):
        return value
    # A workbook cannot hold control characters.
    text = ILLEGAL_CHARACTERS_RE.sub("", value)
    return f"'{text}" if text.startswith(RISKY_STARTS) else text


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
    """Workbook with a frozen header, filters, number formats and readable column widths.

    Rows are written one by one, so the time grows with their number and the memory does not.
    """
    source = iter(rows)
    # The widths stand at the top of the file: they come from the first rows.
    first = [[safe_cell(value) for value in row] for row in islice(source, WIDTH_SAMPLE)]
    book = Workbook(write_only=True)
    sheet = book.create_sheet(title)
    for index, name in enumerate(columns):
        width = max([len(name), *(len(_shown(row[index])) for row in first)])
        sheet.column_dimensions[get_column_letter(index + 1)].width = min(width + 3, MAX_WIDTH)
    sheet.row_dimensions[1].height = 22
    sheet.freeze_panes = "B2"
    sheet.append([_heading(sheet, name) for name in columns])
    count = 1
    for values in chain(first, source):
        sheet.append([_cell(sheet, value) for value in values])
        count += 1
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{count}"
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


def _shown(value: Any) -> str:
    return "" if value is None else str(value)


def _heading(sheet: Any, name: str) -> WriteOnlyCell:
    cell = WriteOnlyCell(sheet, name.replace("_", " "))
    cell.font = Font(bold=True, color="FFFFFF")
    cell.fill = PatternFill("solid", start_color=HEADER_FILL)
    cell.alignment = Alignment(vertical="center")
    return cell


def _cell(sheet: Any, value: Any) -> Any:
    value = safe_cell(value)
    if not isinstance(value, Decimal):
        return value
    cell = WriteOnlyCell(sheet, value)
    cell.number_format = MONEY_FORMAT
    return cell
