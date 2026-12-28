"""From the advice to a received order, in the browser."""

from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from inventory.models import ForecastRun, Product, PurchaseOrder, StockLevel, Warehouse
from inventory.services import analysis, purchasing, stock
from inventory.web import dashboard

Login = Callable[[User], Client]


@pytest.fixture
def nora(as_user: Login, manager: User) -> Client:
    return as_user(manager)


def pick(product: Product, warehouse: Warehouse, quantity: Any) -> dict[str, Any]:
    key = f"{product.pk}:{warehouse.pk}"
    return {"pick": key, f"qty-{key.replace(':', '-')}": quantity}


def test_the_board_groups_by_supplier(nora: Client, planned: Product) -> None:
    page = nora.get("/replenishment/")
    group = page.context["groups"][0]
    assert group["supplier"] == planned.supplier
    assert group["rows"][0].advice.suggested_quantity > 0
    for params in ({"warehouse": "FES"}, {"service": "98"}, {"show": "soon"}, {"service": "7"}):
        assert nora.get("/replenishment/", params).context["groups"]


def test_a_higher_service_level_orders_more(nora: Client, planned: Product) -> None:
    def suggested(level: str) -> int:
        page = nora.get("/replenishment/", {"service": level})
        return int(page.context["groups"][0]["rows"][0].advice.reorder_point)

    assert suggested("90") < suggested("98")


def test_from_the_board_to_a_complete_order(nora: Client, planned: Product, fes: Warehouse) -> None:
    created = nora.post("/replenishment/", pick(planned, fes, 24))
    order = PurchaseOrder.objects.get()
    assert created["Location"] == order.get_absolute_url()
    line = order.lines.get()
    assert (line.quantity_ordered, line.unit_cost) == (24, planned.unit_cost)

    def do(step: str, quantity: int | None = None) -> str:
        data = {} if quantity is None else {f"line-{line.pk}": quantity}
        address = reverse("order_step", args=[order.pk, step])
        return nora.post(address, data, follow=True).content.decode()

    assert "Quantities saved" in do("save", 20)
    assert "sent. Delivery expected" in do("send")
    assert "12 pieces received. The rest stays open." in do("receive", 12)
    order.refresh_from_db()
    assert order.status == PurchaseOrder.Status.PARTIAL
    assert "Enter the received quantity" in do("receive", 0)
    assert "8 pieces received. The order is complete." in do("receive", 8)
    assert "already closed" in do("cancel")
    assert StockLevel.objects.get().quantity == 30
    assert nora.get("/orders/", {"status": "received"}).context["rows"][0]["arrived"] == 20


@pytest.mark.parametrize("quantity", ["0", "-4", "abc", ""])
def test_a_wrong_quantity_creates_nothing(
    nora: Client, planned: Product, fes: Warehouse, quantity: str
) -> None:
    page = nora.post("/replenishment/", pick(planned, fes, quantity), follow=True)
    assert "Enter a quantity" in page.content.decode()
    assert not PurchaseOrder.objects.exists()


def test_nothing_ticked(nora: Client, planned: Product) -> None:
    text = nora.post("/replenishment/", {}, follow=True).content.decode()
    assert "Tick at least one product" in text
    gone = nora.post("/replenishment/", {"pick": "999:999", "qty-999-999": 4}, follow=True)
    assert "no longer exists" in gone.content.decode()


def test_several_suppliers_give_several_drafts(
    nora: Client, make_product: Callable[..., Product], planned: Product,
    fes: Warehouse, casa: Warehouse,
) -> None:  # fmt: skip
    one, two = pick(planned, fes, 4), pick(planned, casa, 5)
    data = one | two | {"pick": [one["pick"], two["pick"]]}
    page = nora.post("/replenishment/", data, follow=True)
    assert "2 drafts created" in page.content.decode()
    assert nora.get("/orders/", {"status": "draft"}).context["results"].paginator.count == 2


def test_a_draft_can_be_cancelled(nora: Client, planned: Product, fes: Warehouse) -> None:
    nora.post("/replenishment/", pick(planned, fes, 4))
    order = PurchaseOrder.objects.get()
    nora.post(reverse("order_step", args=[order.pk, "cancel"]))
    order.refresh_from_db()
    assert order.status == PurchaseOrder.Status.CANCELLED
    assert nora.post(reverse("order_step", args=[order.pk, "burn"])).status_code == 404
    assert nora.get(reverse("order_step", args=[order.pk, "send"])).status_code == 302


def test_order_filters(nora: Client, planned: Product, fes: Warehouse) -> None:
    nora.post("/replenishment/", pick(planned, fes, 4))
    order = PurchaseOrder.objects.get()
    nora.post(reverse("order_step", args=[order.pk, "send"]))
    for params in ({}, {"q": "atlas"}, {"q": order.number}, {"status": "nonsense"}):
        assert nora.get("/orders/", params).context["results"].paginator.count == 1, params
    assert nora.get("/orders/", {"status": "late"}).context["results"].paginator.count == 0


def test_a_viewer_and_an_operator_do_not_order(
    as_user: Login, viewer: User, operator: User, planned: Product, fes: Warehouse
) -> None:
    for user in (viewer, operator):
        client = as_user(user)
        assert client.post("/replenishment/", pick(planned, fes, 4)).status_code == 403
        assert "Create purchase order" not in client.get("/replenishment/").content.decode()


def test_an_operator_receives_only_at_home(
    as_user: Login, nora: Client, operator: User, planned: Product, casa: Warehouse
) -> None:
    nora.post("/replenishment/", pick(planned, casa, 4))
    order = PurchaseOrder.objects.get()
    nora.post(reverse("order_step", args=[order.pk, "send"]))
    data = {f"line-{order.lines.get().pk}": 4}
    address = reverse("order_step", args=[order.pk, "receive"])
    assert as_user(operator).post(address, data).status_code == 403


def test_insight_pages(nora: Client, planned: Product) -> None:
    assert nora.get("/insights/").context["matrix"][0]["cells"][0]["count"] == 1
    assert list(nora.get("/insights/", {"class": "CZ"}).context["products"]) == []
    assert nora.get("/insights/", {"class": "??"}).context["chosen"] == "AX"
    quality = nora.get("/insights/forecasts/")
    assert (quality.context["better"], quality.context["compared"]) == (1, 1)
    assert "50% smaller" in quality.content.decode()
    assert nora.get("/insights/unusual/").context["results"].paginator.count == 1


def test_dashboard_numbers(nora: Client, planned: Product) -> None:
    page = nora.get("/")
    assert ">125 <" in page.content.decode()
    assert page.context["risk_count"] == 1


def test_a_delivery_form_sent_twice_counts_once(
    nora: Client, stocked: Product, fes: Warehouse, manager: User
) -> None:
    order = purchasing.create_order(stocked.supplier, fes, {stocked: 10}, manager)
    purchasing.send_order(order, manager)
    data = {f"line-{order.lines.get().pk}": 5, "request_key": "form-1"}
    for _ in range(2):
        nora.post(reverse("order_step", args=[order.pk, "receive"]), data)
    assert StockLevel.objects.get().quantity == 15


def test_a_closed_warehouse_gets_no_advice(planned: Product, fes: Warehouse) -> None:
    assert analysis.replenishment()
    Warehouse.objects.filter(pk=fes.pk).update(is_active=False)
    assert analysis.replenishment() == []


def test_an_interrupted_analysis_does_not_block_the_next_one(nora: Client) -> None:
    run = ForecastRun.objects.create(history_until=timezone.localdate(), horizon_days=7, model="x")
    assert analysis.is_running()
    ForecastRun.objects.update(started_at=timezone.now() - 2 * analysis.LONGEST_RUN)
    assert not analysis.is_running()
    with pytest.raises(ValueError, match="days of history"):
        analysis.run()
    run.refresh_from_db()
    assert run.status == ForecastRun.Status.FAILED


def test_the_overview_follows_every_change(
    nora: Client, planned: Product, fes: Warehouse, manager: User
) -> None:
    def figures() -> tuple[str, bool]:
        context = nora.get("/").context
        return str(context["value"]), context["risk_count"] > 0

    before = figures()
    assert figures() == before
    stock.record(planned, fes, stock.Kind.RECEIPT, 1000, stock.Details(manager))
    value, _ = figures()
    assert Decimal(value) == Decimal(before[0]) + 1000 * planned.unit_cost


def test_figures_are_computed_once() -> None:
    calls = []
    first = dashboard.remembered("same", lambda: {"number": calls.append(1) or len(calls)})
    second = dashboard.remembered("same", lambda: {"number": calls.append(1) or len(calls)})
    assert first == second == {"number": 1}
