"""The REST API: tokens, rights and every group of routes."""

import json
from collections.abc import Callable
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from inventory.models import ApiToken, Product, StockLevel, StockMovement, Supplier, Warehouse
from inventory.services import purchasing
from inventory.web.account import digest


class Api:
    """Small client that sends a token."""

    def __init__(self, user: User) -> None:
        self.token = f"sp_{user.username}"
        ApiToken.objects.create(
            user=user, label="Test", prefix=self.token[:9], digest=digest(self.token)
        )
        self.client = Client()

    def __call__(self, method: str, path: str, body: Any = None, **headers: str) -> Any:
        response = self.client.generic(
            method,
            f"/api/v1/{path}",
            data=json.dumps(body) if body is not None else "",
            content_type="application/json",
            headers={"Authorization": f"Bearer {self.token}"} | headers,
        )
        response.data = response.json() if response.content else None  # type: ignore[attr-defined]
        return response


@pytest.fixture
def api(manager: User) -> Api:
    return Api(manager)


def sale(product: Product, **values: Any) -> dict[str, Any]:
    return {"sku": product.sku, "warehouse": "FES", "kind": "sale", "quantity": 1} | values


def test_a_token_is_needed(client: Client, db: None) -> None:
    assert client.get("/api/v1/products").status_code == 401
    wrong = client.get("/api/v1/products", headers={"Authorization": "Bearer sp_wrong"})
    assert wrong.status_code == 401


def test_the_session_cookie_is_not_enough(as_user: Callable[..., Client], manager: User) -> None:
    assert as_user(manager).get("/api/v1/products").status_code == 401


def test_a_revoked_token_stops_working(api: Api, manager: User) -> None:
    assert api("GET", "warehouses").status_code == 200
    ApiToken.objects.update(revoked_at=timezone.now())
    assert api("GET", "warehouses").status_code == 401


def test_a_person_who_left_cannot_use_a_token(api: Api, manager: User) -> None:
    manager.is_active = False
    manager.save()
    assert api("GET", "warehouses").status_code == 401


def test_a_person_without_a_role_gets_nothing(make_user: Callable[..., User]) -> None:
    assert Api(make_user(None))("GET", "products").status_code == 403


def test_products_show_stock_per_warehouse(api: Api, stocked: Product, fes: Warehouse) -> None:
    data = api("GET", "products?search=bearing").data
    assert data["count"] == 1
    item = data["items"][0]
    assert item["stock"] == [{"warehouse": "FES", "quantity": 10}]
    assert item["unit_cost"] == "12.50"
    assert api("GET", f"products/{stocked.sku.lower()}").data["sku"] == stocked.sku
    assert api("GET", "products/NOPE").status_code == 404
    assert api("GET", "products?supplier=nobody").data["count"] == 0


def test_catalogue_lists(api: Api, stocked: Product) -> None:
    assert [w["code"] for w in api("GET", "warehouses").data] == ["FES"]
    assert api("GET", "suppliers").data[0]["lead_time_days"] == 9
    assert api("GET", "categories").data[0]["name"] == "Bearings"


def test_a_sale_goes_through_the_ledger(api: Api, stocked: Product, manager: User) -> None:
    answer = api("POST", "movements", sale(stocked, quantity=3, reference="WEB-1"))
    assert answer.status_code == 201
    assert answer.data[0]["quantity"] == -3
    assert answer.data[0]["balance_after"] == 7
    assert answer.data[0]["recorded_by"] == manager.username
    listed = api("GET", f"movements?sku={stocked.sku}&kind=sale").data
    assert [m["reference"] for m in listed["items"]] == ["WEB-1"]


def test_selling_too_much_is_a_conflict(api: Api, stocked: Product) -> None:
    answer = api("POST", "movements", sale(stocked, quantity=11))
    assert answer.status_code == 409
    assert "Only 10 left" in answer.data["detail"]
    assert StockLevel.objects.get().quantity == 10


def test_the_same_key_records_once(api: Api, stocked: Product) -> None:
    first = api("POST", "movements", sale(stocked), **{"Idempotency-Key": "a"})
    again = api("POST", "movements", sale(stocked), **{"Idempotency-Key": "a"})
    assert first.data[0]["id"] == again.data[0]["id"]
    assert StockLevel.objects.get().quantity == 9
    other = api("POST", "movements", sale(stocked, quantity=2), **{"Idempotency-Key": "a"})
    assert other.status_code == 409


def test_a_transfer_and_its_repetition(api: Api, stocked: Product, casa: Warehouse) -> None:
    body = sale(stocked, kind="transfer", quantity=4, to_warehouse="cas")
    for _ in range(2):
        answer = api("POST", "movements", body, **{"Idempotency-Key": "move"})
        assert [m["quantity"] for m in answer.data] == [-4, 4]
    assert StockLevel.objects.get(warehouse=casa).quantity == 4


def test_a_count_needs_a_reason(api: Api, stocked: Product) -> None:
    body = sale(stocked, kind="count", quantity=8)
    assert api("POST", "movements", body).status_code == 400
    answer = api("POST", "movements", body | {"reason": "Yearly count"})
    assert answer.data[0]["quantity"] == -2
    assert api("POST", "movements", body | {"reason": "Yearly count"}).data == []


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"quantity": 0}, 422),
        ({"quantity": -5}, 422),
        ({"kind": "gift"}, 422),
        ({"kind": "transfer"}, 422),
        ({"sku": "NOPE"}, 400),
        ({"warehouse": "NOWHERE"}, 400),
    ],
)
def test_bad_movements_are_explained(
    api: Api, stocked: Product, change: dict[str, Any], status: int
) -> None:
    answer = api("POST", "movements", sale(stocked) | change)
    assert answer.status_code == status
    assert answer.data["detail"]
    assert StockMovement.objects.count() == 1


def test_an_operator_stays_in_the_assigned_warehouse(
    operator: User, stocked: Product, casa: Warehouse
) -> None:
    api = Api(operator)
    assert api("POST", "movements", sale(stocked)).status_code == 201
    assert (
        api("POST", "movements", sale(stocked, warehouse="CAS", kind="receipt")).status_code == 403
    )
    out = sale(stocked, kind="transfer", to_warehouse="CAS")
    assert api("POST", "movements", out).status_code == 403
    count = sale(stocked, kind="count", quantity=5, reason="Count")
    assert api("POST", "movements", count).status_code == 403


def test_a_viewer_only_reads(viewer: User, stocked: Product, supplier: Supplier) -> None:
    api = Api(viewer)
    assert api("GET", "movements").status_code == 200
    assert api("POST", "movements", sale(stocked)).status_code == 403
    order = {
        "supplier": "ATL",
        "warehouse": "FES",
        "lines": [{"sku": stocked.sku, "quantity": 1}],
    }
    assert api("POST", "orders", order).status_code == 403


def test_the_life_of_an_order(api: Api, stocked: Product) -> None:
    lines = [{"sku": stocked.sku, "quantity": 12}]
    created = api("POST", "orders", {"supplier": "atl", "warehouse": "fes", "lines": lines})
    assert created.status_code == 201
    assert created.data["status"] == "draft"
    assert created.data["total"] == "150.00"
    path = f"orders/{created.data['number']}"
    assert api("POST", f"{path}/receive", {"lines": lines}).status_code == 400
    assert api("POST", f"{path}/send").data["status"] == "sent"
    part = api("POST", f"{path}/receive", {"lines": [{"sku": stocked.sku, "quantity": 5}]})
    assert part.data["status"] == "partial"
    assert part.data["lines"][0]["received"] == 5
    assert StockLevel.objects.get().quantity == 15
    assert api("POST", f"{path}/receive", {"lines": lines}).status_code == 400
    assert api("POST", f"{path}/cancel").data["status"] == "cancelled"
    assert api("GET", "orders?status=cancelled").data["count"] == 1
    assert api("GET", path).data["number"] == created.data["number"]


def test_an_order_with_unknown_lines_is_refused(api: Api, stocked: Product) -> None:
    body = {"supplier": "ATL", "warehouse": "FES", "lines": []}
    assert api("POST", "orders", body).status_code == 422
    body["lines"] = [{"sku": "NOPE", "quantity": 1}]
    assert api("POST", "orders", body).status_code == 400
    assert api("POST", "orders", body | {"supplier": "ZZZ"}).status_code == 400


def test_planning_without_a_forecast_is_empty(api: Api, stocked: Product) -> None:
    assert api("GET", "replenishment").data == []
    assert api("GET", f"products/{stocked.sku}/forecast").data == []


def test_the_documentation_is_for_signed_in_people(
    client: Client, as_user: Callable[..., Client], viewer: User
) -> None:
    assert client.get("/api/v1/docs").status_code == 302
    page = as_user(viewer).get("/api/v1/docs")
    assert page.status_code == 200
    assert b"cdn.jsdelivr" not in page.content


def test_requests_are_limited(api: Api, stocked: Product, monkeypatch: pytest.MonkeyPatch) -> None:
    from inventory.api.routes import api as routes  # noqa: PLC0415

    for throttle in routes.throttle:  # type: ignore[union-attr]
        monkeypatch.setattr(throttle, "num_requests", 2)
    assert [api("GET", "warehouses").status_code for _ in range(3)] == [200, 200, 429]


def test_a_key_is_refused_for_another_kind(api: Api, stocked: Product) -> None:
    key = {"Idempotency-Key": "k"}
    assert api("POST", "movements", sale(stocked, kind="receipt"), **key).status_code == 201
    for kind in ("sale", "return"):
        assert api("POST", "movements", sale(stocked, kind=kind), **key).status_code == 409


def test_a_repeated_delivery_is_recorded_once(
    api: Api, stocked: Product, fes: Warehouse, manager: User
) -> None:
    order = purchasing.create_order(stocked.supplier, fes, {stocked: 10}, manager)
    purchasing.send_order(order, manager)
    body = {"lines": [{"sku": stocked.sku, "quantity": 5}]}
    for _ in range(2):
        path = f"orders/{order.number}/receive"
        assert api("POST", path, body, **{"Idempotency-Key": "d"}).status_code == 200
    assert StockLevel.objects.get().quantity == 15


def test_nothing_is_ordered_for_a_closed_warehouse(
    api: Api, stocked: Product, fes: Warehouse
) -> None:
    Warehouse.objects.filter(pk=fes.pk).update(is_active=False)
    body = {"supplier": "ATL", "warehouse": "FES", "lines": [{"sku": stocked.sku, "quantity": 5}]}
    answer = api("POST", "orders", body)
    assert answer.status_code == 400
    assert "closed" in answer.data["detail"]
