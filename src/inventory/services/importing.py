"""Import of products and stock from CSV or Excel: read, check every row, preview, then apply.

Nothing is written to the catalogue before the confirmation. Applying is a single transaction, and
the same rows cannot be applied twice to the same warehouse.
"""

import csv
import hashlib
import io
import json
import math
import re
import zipfile
import zlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from difflib import get_close_matches
from pathlib import PurePath
from typing import Any

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import IntegrityError, transaction
from django.utils import timezone
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from inventory.models import (
    PRINTABLE_CODE,
    Category,
    ImportBatch,
    Product,
    StockLevel,
    Supplier,
    Warehouse,
)
from inventory.services import audit, stock
from inventory.services.exporting import RISKY_STARTS

REQUIRED = ("sku", "name", "category", "supplier", "unit_cost", "sale_price")
OPTIONAL = ("barcode", "description", "quantity", "lead_time_days", "min_order_qty", "pack_size")
COLUMNS = REQUIRED + OPTIONAL
MONEY = ("unit_cost", "sale_price")
WHOLE = {
    "quantity": (0, stock.MAX_QUANTITY),
    "lead_time_days": (1, 180),
    "min_order_qty": (1, stock.MAX_QUANTITY),
    "pack_size": (1, stock.MAX_QUANTITY),
}
TEXT_LIMITS = {"sku": 24, "name": 140, "barcode": 32}
MAX_MONEY = Decimal("99999999.99")
CENT = Decimal("0.01")
# A workbook is a compressed archive: a small file can hide a very large one.
MAX_UNPACKED_BYTES = 50 * 2**20
MAX_COLUMNS = 60
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Errors of the workbook library for a broken archive or broken XML inside it.
DAMAGED = (
    InvalidFileException, zipfile.BadZipFile, zlib.error, SyntaxError, LookupError, ValueError,
    TypeError, OSError,
)  # fmt: skip
THOUSANDS_OR_DECIMALS = re.compile(r"-?\d{1,3}(,\d{3})+")


@dataclass(slots=True)
class Row:
    """One line of the file, with cleaned values, problems and what would happen."""

    line: int
    values: dict[str, Any]
    errors: list[str] = field(default_factory=list)
    action: str = "new"
    changes: dict[str, list[Any]] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        """Form stored in the database."""
        return {
            "line": self.line,
            "values": {k: str(v) if isinstance(v, Decimal) else v for k, v in self.values.items()},
            "errors": self.errors,
            "action": "error" if self.errors else self.action,
            "changes": self.changes,
        }


def read_table(upload: "UploadedFile[Any]") -> list[dict[str, Any]]:
    """Read the first sheet of a workbook, or a CSV file, into dictionaries."""
    size = upload.size or 0
    if size > settings.IMPORT_MAX_BYTES:
        raise ValidationError(f"The file is larger than {settings.IMPORT_MAX_BYTES // 2**20} MB.")
    suffix = PurePath(upload.name or "").suffix.lower()
    content = upload.read()
    if suffix == ".csv":
        table = _read_csv(content)
    elif suffix == ".xlsx":
        table = _read_xlsx(content)
    else:
        raise ValidationError("Choose a .csv or .xlsx file.")
    if not table:
        raise ValidationError("The file is empty.")
    header = [str(cell or "").strip().lower().replace(" ", "_") for cell in table[0]]
    if missing := [name for name in REQUIRED if name not in header]:
        raise ValidationError(f"Missing columns: {', '.join(missing)}.")
    if repeated := sorted({name for name in header if name and header.count(name) > 1}):
        raise ValidationError(f"Repeated columns: {', '.join(repeated)}.")
    rows = [
        {name: value for name, value in zip(header, cells, strict=False) if name in COLUMNS}
        for cells in table[1:]
    ]
    if len(rows) > settings.IMPORT_MAX_ROWS:
        raise ValidationError(f"The file has more than {settings.IMPORT_MAX_ROWS:,} rows.")
    if not any(_filled(row) for row in rows):
        raise ValidationError("The file has a header but no rows.")
    return rows


def _filled(row: Mapping[str, Any]) -> bool:
    return any(str(value or "").strip() for value in row.values())


def _read_csv(content: bytes) -> list[list[Any]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1252", errors="replace")
    try:
        delimiter = csv.Sniffer().sniff(text[:4096], delimiters=",;\t").delimiter
    except csv.Error:
        delimiter = ","
    try:
        # Only the separator is guessed. Quotes follow the standard, as in the export.
        return [list(row) for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    except csv.Error as error:
        raise ValidationError(f"The CSV file cannot be read: {error}.") from error


def _read_xlsx(content: bytes) -> list[list[Any]]:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            unpacked = sum(part.file_size for part in archive.infolist())
        if unpacked > MAX_UNPACKED_BYTES:
            raise ValidationError("The Excel file is too large once it is unpacked.")
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except DAMAGED as error:
        raise ValidationError("The Excel file is damaged or protected.") from error
    try:
        sheet = book.worksheets[0]
        limit = settings.IMPORT_MAX_ROWS + 2
        return [
            list(row)
            for row in sheet.iter_rows(values_only=True, max_row=limit, max_col=MAX_COLUMNS)
        ]
    except DAMAGED as error:
        raise ValidationError("The Excel file is damaged or protected.") from error
    finally:
        book.close()


def _text(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = " ".join(CONTROL.sub(" ", str(value if value is not None else "")).split())
    # The export writes an apostrophe in front of texts that a spreadsheet would execute.
    return text[1:] if text.startswith("'") and text[1:].startswith(RISKY_STARTS) else text


class AmbiguousAmountError(InvalidOperation):
    """1,234 is a thousand in one country and a bit more than one in another."""


def _money(value: Any) -> Decimal:
    text = _text(value).replace("\u00a0", "").replace(" ", "")
    if THOUSANDS_OR_DECIMALS.fullmatch(text):
        raise AmbiguousAmountError
    if "," in text and "." not in text:
        text = text.replace(",", ".")
    amount = Decimal(text)
    if not amount.is_finite():
        raise InvalidOperation
    return amount.quantize(CENT)


class _Checker:
    """Validates rows against the catalogue, which is read once."""

    def __init__(self, warehouse: Warehouse) -> None:
        self.categories = {c.name.casefold(): c for c in Category.objects.all()}
        self.suppliers = {s.name.casefold(): s for s in Supplier.objects.all()}
        self.products = {
            p.sku: p for p in Product.objects.select_related("category", "supplier").all()
        }
        self.barcodes = {p.barcode: p.sku for p in self.products.values()}
        self.levels = dict(
            StockLevel.objects.filter(warehouse=warehouse).values_list("product__sku", "quantity")
        )
        self.seen: dict[str, int] = {}

    def check(self, line: int, raw: Mapping[str, Any]) -> Row:
        """Clean one row and collect all its problems, not only the first one."""
        row = Row(line, {})
        for name, limit in TEXT_LIMITS.items():
            text = _text(raw.get(name))
            if name == "sku":
                text = text.upper()
            if len(text) > limit:
                row.errors.append(f"{name}: at most {limit} characters")
            row.values[name] = text
        row.values["description"] = _text(raw.get("description"))
        for name in ("sku", "name"):
            if not row.values[name]:
                row.errors.append(f"{name}: missing")
        if row.values["sku"] and not PRINTABLE_CODE.fullmatch(row.values["sku"]):
            row.errors.append("sku: only letters without accents, digits and signs")
        self._names(row, raw)
        for name in MONEY:
            self._amount(row, name, raw.get(name))
        for name, bounds in WHOLE.items():
            self._whole(row, name, raw.get(name), bounds)
        self._duplicates(row)
        if not row.errors:
            self._compare(row)
        return row

    def _names(self, row: Row, raw: Mapping[str, Any]) -> None:
        known: Iterable[tuple[str, Mapping[str, Any]]] = (
            ("category", self.categories),
            ("supplier", self.suppliers),
        )
        for name, choices in known:
            text = _text(raw.get(name))
            match = choices.get(text.casefold())
            row.values[name] = match.name if match else text
            if match:
                continue
            if not text:
                row.errors.append(f"{name}: missing")
                continue
            near = get_close_matches(text.casefold(), list(choices), n=1)
            hint = f". Did you mean {choices[near[0]].name}?" if near else ""
            row.errors.append(f"{name}: {text!r} does not exist{hint}")

    def _amount(self, row: Row, name: str, value: Any) -> None:
        label = name.replace("_", " ")
        try:
            amount = _money(value)
        except AmbiguousAmountError:
            row.values[name] = _text(value)
            row.errors.append(f"{label}: {_text(value)!r} is unclear, write it without a comma")
            return
        except InvalidOperation:
            row.values[name] = _text(value)
            row.errors.append(
                f"{label}: {_text(value)!r} is not an amount"
                if _text(value)
                else f"{label}: missing"
            )
            return
        row.values[name] = amount
        if amount < 0:
            row.errors.append(f"{label}: {amount} is negative")
        elif amount > MAX_MONEY:
            row.errors.append(f"{label}: too large")

    def _whole(self, row: Row, name: str, value: Any, bounds: tuple[int, int]) -> None:
        label, text = name.replace("_", " "), _text(value)
        if not text:
            row.values[name] = None
            return
        try:
            number = int(text)
        except ValueError:
            row.values[name] = text
            row.errors.append(f"{label}: {text!r} is not a whole number")
            return
        row.values[name] = number
        low, high = bounds
        if not low <= number <= high:
            row.errors.append(f"{label}: {number:,} is outside {low:,} to {high:,}")

    def _duplicates(self, row: Row) -> None:
        sku, barcode = row.values["sku"], row.values["barcode"]
        if sku:
            if sku in self.seen:
                row.errors.append(f"sku: already on line {self.seen[sku]}")
            self.seen.setdefault(sku, row.line)
        if not barcode and sku not in self.products:
            barcode = sku  # What a new product without a barcode gets.
        if barcode:
            if not PRINTABLE_CODE.fullmatch(barcode):
                row.errors.append("barcode: only letters without accents, digits and signs")
            owner = self.barcodes.setdefault(barcode, sku)
            if owner != sku:
                row.errors.append(f"barcode: already used by {owner}")

    def _compare(self, row: Row) -> None:
        product = self.products.get(row.values["sku"])
        if product is None:
            return
        for name in ("name", *MONEY, "barcode", "description", "category", "supplier"):
            old, new = getattr(product, name), row.values[name]
            if name in {"category", "supplier"}:
                old = old.name
            if new not in {"", None} and old != new:
                row.changes[name] = [str(old), str(new)]
        for name in ("lead_time_days", "min_order_qty", "pack_size"):
            old, new = getattr(product, name), row.values[name]
            if new is not None and old != new:
                row.changes[name] = [old, new]
        quantity, level = row.values["quantity"], self.levels.get(product.sku, 0)
        if quantity is not None and quantity != level:
            row.changes["quantity"] = [level, quantity]
        row.action = "update" if row.changes else "unchanged"


def _check_all(rows: list[dict[str, Any]], warehouse: Warehouse) -> list[Row]:
    checker = _Checker(warehouse)
    # Line 1 is the header. Empty lines are skipped but still counted, as in a spreadsheet.
    return [checker.check(line, raw) for line, raw in enumerate(rows, start=2) if _filled(raw)]


def _fingerprint(rows: list[Row]) -> str:
    """Hash of the rows that can be imported. A row with an error may come back corrected."""
    content = [row.as_json()["values"] for row in rows if not row.errors]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def preview(upload: "UploadedFile[Any]", warehouse: Warehouse, user: User) -> ImportBatch:
    """Check a file and store the result. The catalogue is not touched."""
    rows = _check_all(read_table(upload), warehouse)
    return ImportBatch.objects.create(
        fingerprint=_fingerprint(rows),
        file_name=PurePath(upload.name or "file").name[:160],
        warehouse=warehouse,
        rows=[row.as_json() for row in rows],
        uploaded_by=user,
    )


def previous_application(batch: ImportBatch) -> ImportBatch | None:
    """Earlier import of the same rows into the same warehouse."""
    return ImportBatch.objects.filter(
        fingerprint=batch.fingerprint,
        warehouse=batch.warehouse,
        status=ImportBatch.Status.APPLIED,
    ).first()


def apply(batch: ImportBatch, user: User) -> dict[str, int]:
    """Write the valid rows, all together or not at all. Rows with errors are left out."""
    try:
        return _apply(batch, user)
    except IntegrityError as error:
        raise ValidationError(
            "Somebody saved the same rows or products at the same moment. Check the file again."
        ) from error


@transaction.atomic
def _apply(batch: ImportBatch, user: User) -> dict[str, int]:
    batch = ImportBatch.objects.select_for_update().get(pk=batch.pk)
    if batch.status != ImportBatch.Status.PREVIEW:
        raise ValidationError("This import is already closed.")
    # Checked again: the catalogue may have changed since the preview.
    rows = _check_all([row["values"] for row in batch.rows], batch.warehouse)
    for row, stored in zip(rows, batch.rows, strict=True):
        row.line = stored["line"]
    batch.fingerprint = _fingerprint(rows)
    if earlier := previous_application(batch):
        raise ValidationError(
            f"The same rows were already imported on {earlier.applied_at:%d %b %Y at %H:%M}."
        )
    valid = [row for row in rows if not row.errors]
    if not valid:
        raise ValidationError("There is no valid row to import.")
    categories = {c.name: c for c in Category.objects.all()}
    suppliers = {s.name: s for s in Supplier.objects.all()}
    details = stock.Details(
        user, reason=f"Import of {batch.file_name}"[:200], reference=f"IMP-{batch.pk}"
    )
    counts = {"new": 0, "update": 0, "unchanged": 0}
    # One order for everybody who locks several products: nobody waits for the other in a circle.
    known = dict(Product.objects.values_list("sku", "pk"))
    for row in sorted(valid, key=lambda row: known.get(row.values["sku"], math.inf)):
        counts[row.action] += 1
        if row.action == "unchanged":
            continue
        values = dict(row.values)
        quantity = values.pop("quantity")
        values["category"] = categories[values["category"]]
        values["supplier"] = suppliers[values["supplier"]]
        given = {name: value for name, value in values.items() if value not in {"", None}}
        given.setdefault("barcode", given["sku"])
        if row.action == "update":
            given = {name: values[name] for name in row.changes if name != "quantity"}
        product, _ = Product.objects.update_or_create(sku=row.values["sku"], defaults=given)
        if quantity is not None:
            stock.count(product, batch.warehouse, quantity, details)
        changed = {name: change for name, change in row.changes.items() if name != "quantity"}
        if changed:
            audit.record(user, "changed", product, changed)
    batch.rows = [row.as_json() for row in rows]
    batch.status = ImportBatch.Status.APPLIED
    batch.applied_at = timezone.now()
    batch.save()
    audit.record(user, "imported", batch, counts)
    return counts | {"error": len(rows) - len(valid)}


def discard(batch: ImportBatch) -> None:
    """Close a preview without importing anything."""
    ImportBatch.objects.filter(pk=batch.pk, status=ImportBatch.Status.PREVIEW).update(
        status=ImportBatch.Status.DISCARDED
    )
