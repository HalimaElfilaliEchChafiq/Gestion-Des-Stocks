"""Real parallel transactions. SQLite has no row locks, so these tests need PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import connection

from inventory.models import PurchaseOrder, StockLevel, StockMovement
from inventory.services import purchasing, stock

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]
Kind = StockMovement.Kind


def in_parallel(function, arguments, threads=16):
    barrier = Barrier(min(threads, len(arguments)))

    def run(item):
        index, argument = item
        if index < barrier.parties:
            barrier.wait()
        try:
            return function(argument)
        except stock.InsufficientStockError as error:
            return error
        finally:
            connection.close()

    with ThreadPoolExecutor(threads) as pool:
        return list(pool.map(run, enumerate(arguments)))


def test_a_thousand_sales_of_the_last_hundred_pieces(product, fes, manager):
    details = stock.Details(manager)
    stock.record(product, fes, Kind.RECEIPT, 100, details)
    results = in_parallel(lambda _: stock.record(product, fes, Kind.SALE, 1, details), range(1000))
    accepted = [r for r in results if isinstance(r, StockMovement)]
    assert len(accepted) == 100
    assert len(results) - len(accepted) == 900
    assert StockLevel.objects.get().quantity == 0
    assert sorted(m.balance_after for m in accepted) == list(range(100))
    assert stock.verify_ledger() == []


def test_opposite_transfers_do_not_deadlock(product, fes, casa, manager):
    details = stock.Details(manager)
    for site in (fes, casa):
        stock.record(product, site, Kind.RECEIPT, 500, details)
    pairs = [(fes, casa), (casa, fes)] * 100
    in_parallel(lambda pair: stock.transfer(product, *pair, 1, details), pairs)
    assert set(StockLevel.objects.values_list("quantity", flat=True)) == {500}
    assert stock.verify_ledger() == []


def test_same_request_sent_twice_at_once_is_recorded_once(product, fes, manager):
    details = stock.Details(manager, request_key="double-click")
    results = in_parallel(lambda _: stock.record(product, fes, Kind.RECEIPT, 5, details), range(8))
    assert len({r.pk for r in results}) == 1
    assert StockLevel.objects.get().quantity == 5


def test_first_movement_of_a_product_recorded_in_parallel(product, fes, manager):
    details = stock.Details(manager)
    in_parallel(lambda _: stock.record(product, fes, Kind.RECEIPT, 1, details), range(16))
    assert StockLevel.objects.get().quantity == 16


def test_one_delivery_received_by_two_people_is_not_counted_twice(product, fes, supplier, manager):
    order = purchasing.create_order(supplier, fes, {product: 10}, manager)
    purchasing.send_order(order, manager)
    line = order.lines.get()

    def receive(_):
        try:
            return purchasing.receive_lines(order, {line.pk: 10}, manager)
        except Exception as error:
            return error

    results = in_parallel(receive, range(4))
    assert sum(isinstance(r, list) for r in results) == 1
    assert StockLevel.objects.get().quantity == 10


def test_orders_created_together_get_different_numbers(product, fes, supplier, manager):
    in_parallel(
        lambda _: purchasing.create_order(supplier, fes, {product: 1}, manager),
        range(12),
        threads=12,
    )
    numbers = list(PurchaseOrder.objects.values_list("number", flat=True))
    assert len(set(numbers)) == 12


def test_the_same_transfer_and_count_sent_twice_at_once(product, fes, casa, manager):
    stock.record(product, fes, Kind.RECEIPT, 50, stock.Details(manager))
    move = stock.Details(manager, request_key="move")
    in_parallel(lambda _: stock.transfer(product, fes, casa, 5, move), range(8))
    counted = stock.Details(manager, reason="Count", request_key="count")
    in_parallel(lambda _: stock.count(product, fes, 40, counted), range(8))
    assert StockLevel.objects.get(warehouse=fes).quantity == 40
    assert StockLevel.objects.get(warehouse=casa).quantity == 5
    assert StockMovement.objects.count() == 4


def test_deliveries_with_the_same_products_in_another_order_do_not_deadlock(
    make_product, supplier, fes, manager
):
    first, second = make_product(), make_product()
    orders = []
    for index in range(40):
        pair = (first, second) if index % 2 else (second, first)
        order = purchasing.create_order(supplier, fes, dict.fromkeys(pair, 5), manager)
        orders.append(purchasing.send_order(order, manager))

    def deliver(order):
        lines = order.lines.order_by("pk").values_list("pk", flat=True)
        return purchasing.receive_lines(order, dict.fromkeys(lines, 5), manager)

    in_parallel(deliver, orders)
    assert set(StockLevel.objects.values_list("quantity", flat=True)) == {200}
    assert stock.verify_ledger() == []
