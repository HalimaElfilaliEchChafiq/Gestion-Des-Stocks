"""Movements from the browser: the dialog, the scan screen and the ledger."""

from collections.abc import Callable
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from inventory.models import Product, StockLevel, StockMovement, Warehouse

Login = Callable[[User], Client]


@pytest.fixture
def sam(as_user: Login, operator: User) -> Client:
    return as_user(operator)


def form(warehouse: Warehouse, **values: Any) -> dict[str, Any]:
    return {
        "kind": "receipt", "warehouse": warehouse.pk, "quantity": 5, "request_key": "key-1",
    } | values  # fmt: skip


def test_the_dialog_records_a_movement(sam: Client, stocked: Product, fes: Warehouse) -> None:
    address = reverse("movement_new", args=[stocked.pk])
    assert "Record movement" in sam.get(address).content.decode()
    done = sam.post(address, form(fes))
    assert done.status_code == 204
    assert "5 received. 15 in F" in done["HX-Trigger"]
    movement = StockMovement.objects.first()
    assert movement is not None
    assert movement.recorded_by.username == "sam"
    assert movement.balance_after == 15


def test_a_double_click_is_recorded_once(sam: Client, stocked: Product, fes: Warehouse) -> None:
    address = reverse("movement_new", args=[stocked.pk])
    for _ in range(2):
        assert sam.post(address, form(fes)).status_code == 204
    assert StockLevel.objects.get().quantity == 15


def test_selling_more_than_the_shelf_holds(sam: Client, stocked: Product, fes: Warehouse) -> None:
    address = reverse("movement_new", args=[stocked.pk])
    page = sam.post(address, form(fes, kind="sale", quantity=11))
    assert page.status_code == 422
    assert "Only 10 left, 11 requested." in page.content.decode()


@pytest.mark.parametrize("change", [{"quantity": "-3"}, {"quantity": "x"}, {"kind": "gift"}])
def test_invalid_forms_change_nothing(
    sam: Client, stocked: Product, fes: Warehouse, change: dict[str, str]
) -> None:
    page = sam.post(reverse("movement_new", args=[stocked.pk]), form(fes, **change))
    assert page.status_code == 422
    assert StockMovement.objects.count() == 1


def test_an_operator_cannot_use_another_warehouse(
    sam: Client, stocked: Product, casa: Warehouse
) -> None:
    page = sam.post(reverse("movement_new", args=[stocked.pk]), form(casa))
    assert page.status_code == 422
    assert StockMovement.objects.count() == 1


def test_a_manager_transfers_and_counts(
    as_user: Login, manager: User, stocked: Product, fes: Warehouse, casa: Warehouse
) -> None:
    client = as_user(manager)
    address = reverse("movement_new", args=[stocked.pk])
    moved = client.post(address, form(fes, kind="transfer", target=casa.pk, quantity=4))
    assert moved.status_code == 204
    counted = form(casa, kind="count", quantity=3, reason="Yearly count", request_key="key-2")
    assert "Corrected by -1" in client.post(address, counted)["HX-Trigger"]
    same = counted | {"request_key": "key-3"}
    assert "The count matches" in client.post(address, same)["HX-Trigger"]
    assert client.post(address, counted | {"reason": "", "request_key": "4"}).status_code == 422
    assert client.post(address, form(fes, kind="transfer", request_key="5")).status_code == 422


def test_an_operator_does_not_count(sam: Client, stocked: Product, fes: Warehouse) -> None:
    page = sam.post(reverse("movement_new", args=[stocked.pk]), form(fes, kind="count"))
    assert page.status_code == 422


def test_scanning_finds_a_product_by_barcode_or_sku(sam: Client, stocked: Product) -> None:
    for code in (stocked.barcode, stocked.sku.lower()):
        page = sam.get("/scan/find/", {"code": code})
        assert stocked.name in page.content.decode()
    assert "404404" in sam.get("/scan/find/", {"code": "404404"}).content.decode()
    assert stocked.name in sam.get("/scan/", {"code": stocked.barcode}).content.decode()
    assert sam.get("/scan/", {"code": "404404"}).context["missing"]


def test_scan_then_confirm(sam: Client, stocked: Product) -> None:
    address = reverse("scan_move", args=[stocked.pk])
    data = {"kind": "receipt", "warehouse": "FES", "quantity": 20, "request_key": "scan"}
    page = sam.post(address, data)
    assert page.status_code == 200
    assert page.context["on_hand"] == 30
    assert "20 received" in page.content.decode()
    refused = sam.post(address, data | {"kind": "sale", "quantity": 31, "request_key": "b"})
    assert refused.status_code == 422
    assert "Only 30 left" in refused.content.decode()
    assert sam.post(address, data | {"quantity": "x"}).status_code == 422
    assert sam.post(address, data | {"kind": ""}).status_code == 422


def test_the_scan_screen_respects_the_warehouse(
    sam: Client, stocked: Product, casa: Warehouse
) -> None:
    data = {"kind": "receipt", "warehouse": "CAS", "quantity": 1, "request_key": "scan"}
    assert sam.post(reverse("scan_move", args=[stocked.pk]), data).status_code == 403


def test_the_ledger_page_filters(sam: Client, stocked: Product, fes: Warehouse) -> None:
    sam.post(reverse("movement_new", args=[stocked.pk]), form(fes, kind="sale", reference="SO-9"))
    today = timezone.localdate().isoformat()

    def found(**params: Any) -> int:
        return int(sam.get("/movements/", params).context["results"].paginator.count)

    assert found() == 2
    assert found(kind="sale") == 1
    assert found(kind="transfer") == 0
    assert found(q="so-9") == 1
    assert found(warehouse="CAS") == 0
    assert found(**{"from": today, "to": today}) == 2
    assert found(**{"from": "2999-01-01"}) == 0
    assert found(**{"from": "not a date"}) == 2
    person = StockMovement.objects.latest("pk").recorded_by_id
    assert found(person=person) == 1
    partial = sam.get("/movements/", headers={"HX-Request": "true"})
    assert "<html" not in partial.content.decode()


def test_the_product_ledger_adds_up(sam: Client, stocked: Product, fes: Warehouse) -> None:
    for number in range(3):
        data = form(fes, kind="sale", quantity=2, request_key=str(number))
        sam.post(reverse("movement_new", args=[stocked.pk]), data)
    page = sam.get(reverse("product_ledger", args=[stocked.pk]), {"warehouse": "FES"})
    text = page.content.decode()
    assert "4 movements add up to" in text
    assert "<strong" in text


@pytest.mark.parametrize("wanted", ["csv", "xlsx"])
def test_movements_can_be_exported(sam: Client, stocked: Product, wanted: str) -> None:
    response = sam.get("/movements/export/", {"format": wanted})
    assert response.status_code == 200
    assert f".{wanted}" in response["Content-Disposition"]
    content = b"".join(response) if response.streaming else response.content
    assert content[:2] == b"PK" if wanted == "xlsx" else stocked.sku.encode() in content
