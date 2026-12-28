from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from inventory.models import Category, ImportBatch, Product, Supplier, Warehouse

FILE = (
    b"sku,name,category,supplier,unit_cost,sale_price,quantity\n"
    b"NEW-1,Glove,Bearings,Atlas Bearings,4.10,6.00,40\n"
    b"NEW-2,Glove,Toys,Atlas Bearings,-1,6.00,40\n"
)


@pytest.fixture
def nora(
    as_user: Callable[[User], Client], manager: User, supplier: Supplier, category: Category
) -> Client:
    return as_user(manager)


def send(client: Client, warehouse: Warehouse, content: bytes = FILE) -> ImportBatch:
    file = SimpleUploadedFile("stock.csv", content)
    page = client.post("/imports/", {"file": file, "warehouse": warehouse.pk})
    assert page.status_code == 302
    return ImportBatch.objects.latest("pk")


def test_preview_then_confirm(nora: Client, fes: Warehouse) -> None:
    batch = send(nora, fes)
    page = nora.get(f"/imports/{batch.pk}/")
    text = page.content.decode()
    assert page.context["counts"] == {"new": 1, "error": 1}
    assert "unit cost: -1.00 is negative" in text
    assert not Product.objects.exists()
    done = nora.post(f"/imports/{batch.pk}/", follow=True).content.decode()
    assert "Imported: 1 new" in done
    assert Product.objects.count() == 1
    again = send(nora, fes)
    refused = nora.post(f"/imports/{again.pk}/", follow=True).content.decode()
    assert "already" in refused
    assert Product.objects.count() == 1


def test_a_preview_can_be_discarded(nora: Client, fes: Warehouse) -> None:
    batch = send(nora, fes)
    nora.post(f"/imports/{batch.pk}/", {"discard": "1"})
    batch.refresh_from_db()
    assert batch.status == ImportBatch.Status.DISCARDED


def test_a_wrong_file_is_explained(nora: Client, fes: Warehouse) -> None:
    file = SimpleUploadedFile("stock.csv", b"hello")
    page = nora.post("/imports/", {"file": file, "warehouse": fes.pk})
    assert page.status_code == 422
    assert "Missing columns" in page.content.decode()
