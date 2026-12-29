"""Large files, strange input and people who act at the same moment."""

import io
import os
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import Client
from openpyxl import load_workbook

from inventory.models import ForecastRun, ImportBatch, Product, StockMovement, Warehouse
from inventory.services import exporting, importing, stock
from inventory.services.permissions import Access, Role
from inventory.web.forms import ProductForm

Login = Callable[[User], Client]
HUGE = "9" * 30


def test_the_time_to_write_a_workbook_grows_with_its_rows() -> None:
    """Processor time, so that a slow or busy computer gives the same result."""

    def write(rows: int) -> tuple[bytes, float]:
        lines = [("2026-12-01", f"SKU-{n}", "Ball bearing", n) for n in range(rows)]
        start = time.process_time()
        content = exporting.as_xlsx("Movements", ("time", "sku", "product", "quantity"), lines)
        return content, time.process_time() - start

    _, small = write(4_000)
    content, large = write(20_000)
    assert large < 15 * small  # five times the rows; a slow algorithm would need 25 times
    sheet = load_workbook(io.BytesIO(content)).active
    assert sheet is not None
    assert (sheet.max_row, sheet.freeze_panes) == (20_001, "B2")
    assert sheet.auto_filter.ref == "A1:D20001"
    assert sheet["A1"].font.bold


def test_control_characters_never_reach_the_ledger_or_a_workbook(
    stocked: Product, fes: Warehouse, manager: User
) -> None:
    details = stock.Details(manager, reason="Broken\x0b box\x00", reference="A\x071")
    line = stock.record(stocked, fes, stock.Kind.ISSUE, 1, details)
    assert (line.reason, line.reference) == ("Broken box", "A 1")
    book = load_workbook(io.BytesIO(exporting.as_xlsx("T", ("text",), [("Pipe\x0b 1/2",)])))
    assert book.active is not None
    assert book.active["A2"].value == "Pipe 1/2"


def test_an_export_with_inch_marks_survives_its_own_import(
    make_product: Callable[..., Product], fes: Warehouse, manager: User
) -> None:
    for number in range(120):
        make_product(name=f"Ball bearing number {number}")
    make_product(sku="ZZ-1", name='Hose 3/4" rubber')
    make_product(sku="ZZ-2", name='Pipe 1/2", steel')
    products = Product.objects.prefetch_related("levels")
    rows = exporting.product_rows(products, [fes])
    text = "".join(exporting.as_csv(exporting.product_columns([fes]), rows))
    batch = importing.preview(SimpleUploadedFile("all.csv", text.encode()), fes, manager)
    assert {row["action"] for row in batch.rows} == {"unchanged"}


def test_a_workbook_that_unpacks_to_a_huge_size_is_refused(fes: Warehouse, manager: User) -> None:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/sharedStrings.xml", b" " * (importing.MAX_UNPACKED_BYTES + 1))
    assert len(output.getvalue()) < 2**20
    with pytest.raises(ValidationError, match="too large once it is unpacked"):
        importing.preview(SimpleUploadedFile("bomb.xlsx", output.getvalue()), fes, manager)


def test_two_confirmations_at_once_are_explained(
    fes: Warehouse, manager: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    def collide(batch: ImportBatch, user: User) -> dict[str, int]:
        raise IntegrityError

    monkeypatch.setattr(importing, "_apply", collide)
    with pytest.raises(ValidationError, match="at the same moment"):
        importing.apply(ImportBatch(), manager)


@pytest.mark.parametrize(
    "address",
    [
        f"/labels/?id={HUGE}",
        f"/products/?category={HUGE}",
        f"/movements/?person={HUGE}",
        f"/audit/?person={HUGE}",
    ],
)
def test_impossible_keys_in_an_address_are_ignored(
    as_user: Login, make_user: Callable[..., User], address: str
) -> None:
    assert as_user(make_user("Admin")).get(address).status_code == 200


def test_an_impossible_key_in_a_form_is_ignored(as_user: Login, manager: User) -> None:
    response = as_user(manager).post("/replenishment/", {"pick": f"{HUGE}:1"}, follow=True)
    assert "Tick at least one product" in response.content.decode()


def test_the_barcode_wins_over_a_sku_that_looks_the_same(
    make_product: Callable[..., Product], as_user: Login, manager: User
) -> None:
    make_product(sku="555", name="Another product")
    scanned = make_product(barcode="555", name="Scanned product")
    page = as_user(manager).get("/scan/?code=555").content.decode()
    assert scanned.name in page
    assert "Another product" not in page


def test_a_sku_cannot_repeat_the_barcode_of_another_product(
    make_product: Callable[..., Product],
) -> None:
    first, second = make_product(barcode="555"), make_product()
    values = {
        "name": "X", "sku": "555", "barcode": first.sku, "category": first.category_id,
        "supplier": first.supplier_id, "unit_cost": "1", "sale_price": "2",
        "min_order_qty": 1, "pack_size": 1,
    }  # fmt: skip
    form = ProductForm(values, instance=second)
    assert "barcode of" in str(form.errors["sku"])
    assert "SKU of" in str(form.errors["barcode"])


def test_a_picture_has_a_maximum_size(product: Product) -> None:
    form = ProductForm({}, {"photo": SimpleUploadedFile("p.png", b"x")}, instance=product)
    form.cleaned_data = {"photo": SimpleUploadedFile("p.png", b"x" * (5 * 2**20 + 1))}
    with pytest.raises(ValidationError, match="at most 5 MB"):
        form.clean_photo()


def test_a_superuser_who_becomes_a_viewer_loses_the_rights(
    as_user: Login, make_user: Callable[..., User]
) -> None:
    root = User.objects.create_superuser("root", password="a-long-pass-1", first_name="R")
    client = as_user(make_user("Admin", "boss"))
    assert "root" in client.get("/people/").content.decode()
    values = {
        "first_name": "R", "last_name": "T", "username": "root", "role": Role.VIEWER,
        "is_active": "on",
    }  # fmt: skip
    assert client.post(f"/people/{root.pk}/", values).status_code == 204
    root = User.objects.get(pk=root.pk)
    assert Access(root).role == Role.VIEWER


def test_an_ended_session_sends_the_whole_page_to_the_login(client: Client, db: None) -> None:
    headers = {"HX-Request": "true", "HX-Current-URL": "http://testserver/products/?q=a"}
    response = client.get("/products/", headers=headers)
    assert response.status_code == 204
    assert response["HX-Redirect"] == "/login/?next=%2Fproducts%2F"


def test_a_running_analysis_does_not_hide_the_last_forecast(
    planned: Product, as_user: Login, manager: User
) -> None:
    done = ForecastRun.objects.get()
    ForecastRun.objects.create(
        status=ForecastRun.Status.RUNNING, history_until=done.history_until,
        horizon_days=done.horizon_days, model="blend",
    )  # fmt: skip
    page = as_user(manager).get("/overview/activity/")
    assert page.context["run"] == done
    assert page.context["has_forecast"]


def test_behind_a_proxy_a_wrong_password_only_slows_down_its_own_address(
    client: Client, viewer: User, settings: Any
) -> None:
    settings.SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    wrong = {"username": viewer.username, "password": "wrong"}
    right = wrong | {"password": "a-long-pass-1"}
    for _ in range(9):
        client.post("/login/", wrong, headers={"X-Forwarded-For": "1.1.1.1, 203.0.113.9"})
    blocked = client.post("/login/", right, headers={"X-Forwarded-For": "203.0.113.9"})
    assert "Too many attempts" in blocked.content.decode()
    other = client.post("/login/", right, headers={"X-Forwarded-For": "198.51.100.4"})
    assert other.status_code == 302


def test_one_question_at_a_time_per_person(as_user: Login, manager: User) -> None:
    client = as_user(manager)
    cache.set(f"assistant:{manager.pk}", 1)
    answer = client.post("/assistant/", {"question": "What should I order today?"})
    assert "still working on your last question" in answer.content.decode()
    cache.delete(f"assistant:{manager.pk}")
    answer = client.post("/assistant/", {"question": "What should I order today?"})
    assert "still working" not in answer.content.decode()


@pytest.mark.slow
def test_the_server_counts_in_files_that_all_processes_share() -> None:
    """The library chooses its storage when it is imported, so the order matters."""
    code = (
        "import runpy; runpy.run_path('gunicorn.conf.py'); "
        "from prometheus_client import values; print(values.ValueClass.__name__)"
    )
    environment = {k: v for k, v in os.environ.items() if k != "PROMETHEUS_MULTIPROC_DIR"}
    result = subprocess.run(  # noqa: S603 - fixed command
        [sys.executable, "-c", code], env=environment, capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "MmapedValue"


def test_the_ledger_export_of_a_year_is_complete(
    stocked: Product, as_user: Login, viewer: User
) -> None:
    response: Any = as_user(viewer).get("/movements/export/?format=xlsx")
    content = b"".join(response.streaming_content) if response.streaming else response.content
    sheet = load_workbook(io.BytesIO(content)).active
    assert sheet is not None
    assert sheet.max_row == StockMovement.objects.count() + 1
