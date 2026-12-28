import csv
import io
import zipfile
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook, load_workbook

from inventory.models import AuditEntry, Category, ImportBatch, Product, StockLevel, StockMovement
from inventory.services import exporting, importing, stock

HEADER = "sku,name,category,supplier,unit_cost,sale_price,quantity"
GOOD = "NEW-1,Nitrile glove,Bearings,Atlas Bearings,4.10,6.00,40"


def upload(*lines: str, name: str = "stock.csv", encoding: str = "utf-8") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, "\n".join((HEADER, *lines)).encode(encoding))


@pytest.fixture
def check(supplier, category, fes, manager):
    return lambda *lines, **options: importing.preview(upload(*lines, **options), fes, manager)


def test_the_preview_changes_nothing(check):
    batch = check(GOOD)
    assert batch.status == ImportBatch.Status.PREVIEW
    assert batch.rows[0]["action"] == "new"
    assert not Product.objects.exists()


def test_new_rows_create_products_and_ledger_lines(check, manager):
    done = importing.apply(check(GOOD), manager)
    assert done == {"new": 1, "update": 0, "unchanged": 0, "error": 0}
    product = Product.objects.get()
    assert (product.unit_cost, product.barcode) == (Decimal("4.10"), "NEW-1")
    movement = StockMovement.objects.get()
    assert (movement.quantity, movement.kind) == (40, "adjustment")
    assert movement.reference.startswith("IMP-")
    assert AuditEntry.objects.filter(action="imported").exists()
    assert stock.verify_ledger() == []


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        (",Glove,Bearings,Atlas Bearings,1,2,3", "sku: missing"),
        ("A-1,,Bearings,Atlas Bearings,1,2,3", "name: missing"),
        ("A-1,Glove,Bearing,Atlas Bearings,1,2,3", "Did you mean Bearings?"),
        ("A-1,Glove,Toys,Atlas Bearings,1,2,3", "'Toys' does not exist"),
        ("A-1,Glove,,Atlas Bearings,1,2,3", "category: missing"),
        ("A-1,Glove,Bearings,Atlas Bearings,-1,2,3", "unit cost: -1.00 is negative"),
        ("A-1,Glove,Bearings,Atlas Bearings,abc,2,3", "'abc' is not an amount"),
        ("A-1,Glove,Bearings,Atlas Bearings,NaN,2,3", "is not an amount"),
        ("A-1,Glove,Bearings,Atlas Bearings,,2,3", "unit cost: missing"),
        ('A-1,Glove,Bearings,Atlas Bearings,"1,234",2,3', "write it without a comma"),
        ("\u00e9-1,Glove,Bearings,Atlas Bearings,1,2,3", "only letters without accents"),
        ("A-1,Glove,Bearings,Atlas Bearings,999999999999,2,3", "too large"),
        ("A-1,Glove,Bearings,Atlas Bearings,1,2,-3", "is outside"),
        ("A-1,Glove,Bearings,Atlas Bearings,1,2,2.5", "'2.5' is not a whole number"),
        (f"{'A' * 25},Glove,Bearings,Atlas Bearings,1,2,3", "at most 24 characters"),
    ],
)
def test_every_mistake_is_explained(check, line, problem):
    row = check(line).rows[0]
    assert row["action"] == "error"
    assert any(problem in text for text in row["errors"]), row["errors"]


def test_rows_with_errors_are_left_out(check, manager):
    done = importing.apply(check(GOOD, "A-1,,,,,,"), manager)
    assert done["error"] == 1
    assert Product.objects.count() == 1


def test_a_repeated_sku_is_reported_with_its_line(check):
    rows = check(GOOD, "", GOOD.lower().replace("bearings", "Bearings")).rows
    assert [row["line"] for row in rows] == [2, 4]
    assert "sku: already on line 2" in rows[1]["errors"]


def test_the_same_file_is_not_applied_twice(check, manager):
    importing.apply(check(GOOD), manager)
    again = check(GOOD)
    assert importing.previous_application(again) is not None
    with pytest.raises(ValidationError, match="already imported"):
        importing.apply(again, manager)
    assert StockLevel.objects.get().quantity == 40
    assert StockMovement.objects.count() == 1


def test_applying_one_batch_twice_is_refused(check, manager):
    batch = check(GOOD)
    importing.apply(batch, manager)
    with pytest.raises(ValidationError, match="already closed"):
        importing.apply(batch, manager)


def test_an_update_changes_only_what_differs(check, stocked, manager):
    line = f"{stocked.sku},{stocked.name},Bearings,Atlas Bearings,12.50,21.00,7"
    batch = check(line)
    assert batch.rows[0]["changes"] == {"sale_price": ["19.90", "21.00"], "quantity": [10, 7]}
    importing.apply(batch, manager)
    stocked.refresh_from_db()
    assert stocked.sale_price == Decimal("21.00")
    assert StockLevel.objects.get().quantity == 7


def test_nothing_is_saved_when_one_row_fails_in_the_middle(check, manager, monkeypatch):
    batch = check(GOOD, GOOD.replace("NEW-1", "NEW-2"))
    calls = []

    def fail_second(*args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise ValidationError("disk full")

    monkeypatch.setattr(stock, "count", fail_second)
    with pytest.raises(ValidationError):
        importing.apply(batch, manager)
    assert not Product.objects.exists()
    batch.refresh_from_db()
    assert batch.status == ImportBatch.Status.PREVIEW


def test_a_discarded_batch_stays_closed(check, manager):
    batch = check(GOOD)
    importing.discard(batch)
    with pytest.raises(ValidationError):
        importing.apply(batch, manager)


def test_a_batch_without_a_valid_row(check, manager):
    with pytest.raises(ValidationError, match="no valid row"):
        importing.apply(check("A-1,,,,,,"), manager)


@pytest.mark.parametrize(
    ("file", "problem"),
    [
        (SimpleUploadedFile("stock.pdf", b"x"), "Choose a .csv or .xlsx"),
        (SimpleUploadedFile("stock.csv", b""), "empty"),
        (SimpleUploadedFile("stock.csv", b"sku,name\n1,2"), "Missing columns: category"),
        (SimpleUploadedFile("stock.csv", HEADER.encode()), "no rows"),
        (SimpleUploadedFile("stock.csv", f"{HEADER},sku\n".encode()), "Repeated columns: sku"),
        (SimpleUploadedFile("stock.xlsx", b"not a workbook"), "damaged"),
    ],
)
def test_unreadable_files(file, problem):
    with pytest.raises(ValidationError, match=problem):
        importing.read_table(file)


def test_size_limits(settings):
    settings.IMPORT_MAX_ROWS = 1
    with pytest.raises(ValidationError, match="more than 1 rows"):
        importing.read_table(upload(GOOD, GOOD))
    settings.IMPORT_MAX_BYTES = 10
    with pytest.raises(ValidationError, match="larger"):
        importing.read_table(upload(GOOD))


def test_other_separators_and_old_encodings():
    text = f"{HEADER}\n{GOOD}".replace(",", ";").replace("Nitrile", "Café")
    rows = importing.read_table(SimpleUploadedFile("a.csv", text.encode("cp1252")))
    assert rows[0]["name"] == "Café glove"


def test_amounts_with_a_comma(check):
    line = 'A-1,Glove,Bearings,Atlas Bearings,"4,10",1 200,3'
    assert check(line).rows[0]["values"]["unit_cost"] == "4.10"


def test_an_excel_file_is_read_like_a_csv(supplier, category, fes, manager):
    book = Workbook()
    book.active.append(HEADER.split(","))
    book.active.append(["NEW-1", "Glove", "Bearings", "Atlas Bearings", 4.1, 6, 40.0])
    output = io.BytesIO()
    book.save(output)
    batch = importing.preview(SimpleUploadedFile("a.xlsx", output.getvalue()), fes, manager)
    assert batch.rows[0]["errors"] == []
    assert batch.rows[0]["values"]["quantity"] == 40


@pytest.mark.parametrize("chosen", [False, True])
def test_an_export_can_be_imported_again(stocked, fes, casa, details, manager, chosen):
    """The file never carries the stock of two warehouses into one."""
    stock.record(stocked, casa, stock.Kind.RECEIPT, 20, details)
    stocked.name = "-40 C grease"
    stocked.save()
    sites = [casa, fes]
    rows = list(exporting.product_rows([stocked], sites, fes if chosen else None))
    assert rows[0][7] == (10 if chosen else None)
    assert rows[0][-2:] == (20, 10)
    text = "".join(exporting.as_csv(exporting.product_columns(sites), rows))
    batch = importing.preview(SimpleUploadedFile("a.csv", text.encode()), fes, manager)
    assert batch.rows[0]["action"] == "unchanged"


def test_formulas_are_exported_as_text():
    text = "".join(exporting.as_csv(["name"], [["=HYPERLINK(1)"], ["+1"], ["plain"], [-5]]))
    values = [row[0] for row in csv.reader(io.StringIO(text))]
    assert values[1:] == ["'=HYPERLINK(1)", "'+1", "plain", "-5"]


def test_the_workbook_keeps_its_formatting():
    content = exporting.as_xlsx("Products", ["name", "unit_cost"], [["Glove", Decimal("4.10")]])
    sheet = load_workbook(io.BytesIO(content)).active
    assert sheet["A1"].font.bold
    assert sheet["B2"].number_format == "#,##0.00"
    assert sheet.freeze_panes == "B2"
    assert sheet.auto_filter.ref == "A1:B2"


def test_a_corrected_row_can_be_imported_from_the_same_file(check, manager):
    lines = (GOOD, "NEW-2,Work glove,Gloves,Atlas Bearings,4.10,6.00,5")
    assert importing.apply(check(*lines), manager)["error"] == 1
    Category.objects.create(name="Gloves")
    again = check(*lines)
    assert importing.previous_application(again) is None
    assert importing.apply(again, manager)["new"] == 1
    with pytest.raises(ValidationError, match="already imported"):
        importing.apply(check(*lines), manager)


def test_changed_prices_are_in_the_audit_trail(check, stocked, manager):
    line = f"{stocked.sku},{stocked.name},Bearings,Atlas Bearings,13.00,19.90,10"
    importing.apply(check(line), manager)
    entry = AuditEntry.objects.get(action="changed")
    assert entry.changes == {"unit_cost": ["12.50", "13.00"]}


def test_a_new_sku_that_equals_a_known_barcode_is_reported(check, product):
    batch = check(f"{product.barcode},Glove,Bearings,Atlas Bearings,1,2,3")
    assert batch.rows[0]["errors"] == [f"barcode: already used by {product.sku}"]


def test_a_workbook_with_broken_xml_is_explained(fes, manager):
    content = io.BytesIO()
    Workbook().save(content)
    broken = io.BytesIO()
    with zipfile.ZipFile(content) as good, zipfile.ZipFile(broken, "w") as bad:
        for name in good.namelist():
            data = good.read(name)
            bad.writestr(name, data[:-40] if "sheet1" in name else data)
    with pytest.raises(ValidationError, match="damaged"):
        importing.preview(SimpleUploadedFile("a.xlsx", broken.getvalue()), fes, manager)
