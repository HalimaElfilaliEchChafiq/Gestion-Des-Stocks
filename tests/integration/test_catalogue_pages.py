"""Product list, product page, product form, labels, search, setup and audit log."""

import csv
import io
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse
from PIL import Image

from inventory.models import AuditEntry, Category, Product, Supplier, Warehouse
from inventory.services import stock
from inventory.web.forms import ProductForm

ATTACK = "</script><script>alert(1)</script>"
Login = Callable[[User], Client]


@pytest.fixture
def nora(as_user: Login, manager: User) -> Client:
    return as_user(manager)


def values(product: Product, **changes: Any) -> dict[str, Any]:
    return {
        "name": product.name, "sku": product.sku, "barcode": product.barcode,
        "category": product.category_id, "supplier": product.supplier_id,
        "unit_cost": "12.50", "sale_price": "19.90", "min_order_qty": 1, "pack_size": 1,
        "is_active": "on",
    } | changes  # fmt: skip


def test_a_name_with_a_script_stays_text(nora: Client, planned: Product) -> None:
    Product.objects.filter(pk=planned.pk).update(name=ATTACK)
    addresses = [
        "/", "/overview/activity/", "/products/", f"/products/{planned.pk}/", "/movements/",
        "/replenishment/", "/insights/", "/insights/forecasts/", "/insights/unusual/",
        f"/labels/?id={planned.pk}", "/search/?q=script", f"/scan/?code={planned.barcode}",
        f"/movements/new/{planned.pk}/",
    ]  # fmt: skip
    for address in addresses:
        text = nora.get(address).content.decode()
        assert ATTACK not in text, address
        assert "<script>alert" not in text, address
    answer = nora.post("/assistant/", {"question": "What will run out in the next two weeks?"})
    assert ATTACK not in answer.content.decode()
    assert "&lt;/script&gt;" in answer.content.decode()


def test_chart_data_is_valid_json(nora: Client, planned: Product, fes: Warehouse) -> None:
    page = nora.get(f"/products/{planned.pk}/?warehouse=FES").content.decode()
    start = page.index('type="application/json">') + len('type="application/json">')
    data = json.loads(page[start : page.index("</script>", start)])
    assert data["on_hand"] == 10
    assert data["mean"][0] == 2.0
    assert data["stockout_on"]


@pytest.mark.parametrize("field", ["unit_cost", "sale_price"])
def test_negative_prices_are_refused_by_form_and_database(product: Product, field: str) -> None:
    form = ProductForm(values(product, **{field: "-50"}), instance=product)
    assert not form.is_valid()
    assert field in form.errors
    with pytest.raises(IntegrityError), transaction.atomic():
        Product.objects.filter(pk=product.pk).update(**{field: "-50"})


def test_create_and_change_a_product(nora: Client, product: Product) -> None:
    data = values(product, name="Men's safety boots, size 42", sku="BOT-42", barcode="4242")
    created = nora.post("/products/new/", data)
    boots = Product.objects.get(sku="BOT-42")
    assert created["Location"] == boots.get_absolute_url()
    assert "Men&#x27;s safety boots" in nora.get(boots.get_absolute_url()).content.decode()
    nora.post(reverse("product_edit", args=[boots.pk]), data | {"sale_price": "25.00"})
    entry = AuditEntry.objects.filter(action="changed").get()
    assert entry.changes == {"sale_price": ["19.90", "25.00"]}


def test_a_duplicate_sku_is_explained(nora: Client, product: Product) -> None:
    page = nora.post("/products/new/", values(product, barcode="other"))
    assert page.status_code == 422
    assert "already exists" in page.content.decode()


def test_the_form_has_no_stock_field(nora: Client, stocked: Product) -> None:
    form = nora.get(reverse("product_edit", args=[stocked.pk])).context["form"]
    assert not {"stock", "quantity"} & set(form.fields)


def test_filters_and_sorting(
    nora: Client, make_product: Callable[..., Product], stocked: Product, casa: Warehouse
) -> None:
    glove = make_product(name="Nitrile glove", unit_cost="1.00")
    make_product(name="Retired glove", is_active=False)

    def names(**params: Any) -> list[str]:
        return [row["product"].name for row in nora.get("/products/", params).context["rows"]]

    assert names() == [stocked.name, glove.name]
    assert names(q="glove nitr") == [glove.name]
    assert names(q=stocked.barcode) == [stocked.name]
    assert names(sort="-stock") == [stocked.name, glove.name]
    assert names(sort="cost") == [glove.name, stocked.name]
    assert names(sort="nonsense")
    assert names(state="inactive") == ["Retired glove"]
    assert names(supplier=99999) == []
    assert names(size="25", page="99")
    assert names(**{"class": "AX"}) == []


@pytest.mark.parametrize("wanted", ["csv", "xlsx"])
def test_export(nora: Client, stocked: Product, wanted: str) -> None:
    response = nora.get("/products/export/", {"format": wanted, "warehouse": "FES"})
    content = b"".join(response) if response.streaming else response.content
    assert content[:2] == b"PK" if wanted == "xlsx" else stocked.sku.encode() in content


def test_labels_carry_both_codes(nora: Client, product: Product) -> None:
    product.barcode = "2000000010007"
    product.save()
    page = nora.get("/labels/", {"id": product.pk, "copies": 3})
    assert len(page.context["labels"]) == 3
    assert page.content.decode().count("2000000010007") >= 3
    product.barcode = "ABC-1"
    product.save()
    assert "ABC-1" in nora.get("/labels/", {"id": product.pk, "copies": "x"}).content.decode()


def test_search_finds_products_orders_and_pages(nora: Client, stocked: Product) -> None:
    text = nora.get("/search/", {"q": "bearing"}).content.decode()
    assert stocked.get_absolute_url() in text
    assert "/replenishment/" in nora.get("/search/", {"q": "replen"}).content.decode()
    assert "/people/" not in nora.get("/search/").content.decode()


def test_setup_lists_and_dialogs(nora: Client, supplier: Supplier, category: Category) -> None:
    for tab in ("suppliers", "categories", "warehouses"):
        assert nora.get("/setup/", {"tab": tab}).status_code == 200
    data = {"name": "Boreal Tools", "code": "BOR", "lead_time_days": 6, "lead_time_spread_days": 1}
    assert nora.post("/setup/supplier/new/", data).status_code == 204
    changed = nora.post(f"/setup/supplier/{supplier.pk}/", data | {"name": "Atlas", "code": "ATL"})
    assert changed.status_code == 204
    assert AuditEntry.objects.filter(action="changed").get().changes["name"] == [
        "Atlas Bearings",
        "Atlas",
    ]
    assert nora.post("/setup/category/new/", {"name": category.name}).status_code == 422
    assert nora.get("/setup/planet/new/").status_code == 404
    assert nora.get("/setup/warehouse/new/").status_code == 403


def test_the_audit_log_filters(nora: Client, supplier: Supplier) -> None:
    nora.post("/setup/category/new/", {"name": "Anchors"})
    assert "Anchors" in nora.get("/audit/").content.decode()
    assert "Anchors" not in nora.get("/audit/", {"q": "zzz"}).content.decode()
    assert "Anchors" in nora.get("/audit/", {"type": "category"}).content.decode()


def test_the_export_of_empty_products_keeps_the_other_stock(
    nora: Client, stocked: Product, fes: Warehouse, casa: Warehouse, details: stock.Details
) -> None:
    stock.record(stocked, casa, stock.Kind.RECEIPT, 1, details)
    stock.record(stocked, casa, stock.Kind.SALE, 1, details)
    address = reverse("product_export") + "?format=csv&state=empty"
    text = b"".join(nora.get(address + "&warehouse=FES").streaming_content).decode("utf-8-sig")
    row = next(csv.DictReader(io.StringIO(text)))
    assert (row["quantity"], row["stock_fes"], row["stock_cas"]) == ("10", "10", "0")


def test_an_uploaded_picture_is_shown_to_signed_in_people(
    nora: Client, client: Client, product: Product, settings: Any, tmp_path: Path
) -> None:
    settings.MEDIA_ROOT = tmp_path
    address = reverse("product_photo", args=[product.pk])
    assert nora.get(address).status_code == 404
    content = io.BytesIO()
    Image.new("RGB", (4, 4)).save(content, "PNG")
    product.photo.save("glove.png", ContentFile(content.getvalue()))
    assert address in nora.get(product.get_absolute_url()).content.decode()
    answer = nora.get(address)
    assert (answer.status_code, answer["Content-Type"]) == (200, "image/png")
    answer.close()
    assert client.get(address).status_code == 302


@pytest.mark.parametrize("query", ["category=²", "size=²", "supplier=x"])
def test_odd_numbers_in_the_address_are_ignored(nora: Client, product: Product, query: str) -> None:
    assert nora.get(f"{reverse('product_list')}?{query}").status_code == 200


def test_skus_are_stored_in_capitals(nora: Client, product: Product) -> None:
    nora.post(reverse("product_create"), values(product, sku="low-1", barcode="low-1"))
    assert Product.objects.filter(sku="LOW-1").exists()
    refused = nora.post(reverse("product_create"), values(product, sku="N-1", barcode="caf\u00e9"))
    assert refused.status_code == 422
