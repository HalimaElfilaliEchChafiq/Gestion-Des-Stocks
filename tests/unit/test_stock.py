import random
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models import Sum
from django.utils import timezone
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from inventory.models import StockLevel, StockMovement
from inventory.models.stock import LedgerImmutableError
from inventory.services import stock

Kind = StockMovement.Kind


def level(product, warehouse):
    return StockLevel.objects.get(product=product, warehouse=warehouse).quantity


@pytest.mark.parametrize(
    ("kind", "quantity", "expected"),
    [(Kind.RECEIPT, 5, 15), (Kind.SALE, 4, 6), (Kind.ISSUE, 10, 0), (Kind.RETURN, 1, 11)],
)
def test_each_kind_moves_stock_in_the_right_direction(
    stocked, fes, details, kind, quantity, expected
):
    movement = stock.record(stocked, fes, kind, quantity, details)
    assert level(stocked, fes) == expected
    assert movement.balance_after == expected
    assert abs(movement.quantity) == quantity
    assert movement.recorded_by == details.user


def test_sale_of_more_than_available_is_refused_and_leaves_no_trace(stocked, fes, details):
    with pytest.raises(stock.InsufficientStockError) as error:
        stock.record(stocked, fes, Kind.SALE, 11, details)
    assert (error.value.available, error.value.requested) == (10, 11)
    assert error.value.messages == ["Only 10 left, 11 requested."]
    assert level(stocked, fes) == 10
    assert StockMovement.objects.count() == 1


def test_sale_of_the_last_piece_twice(stocked, fes, details):
    stock.record(stocked, fes, Kind.SALE, 10, details)
    with pytest.raises(stock.InsufficientStockError, match=r"Just sold\. 0 left\."):
        stock.record(stocked, fes, Kind.SALE, 1, details)
    assert level(stocked, fes) == 0


@pytest.mark.parametrize("quantity", [0, -1, stock.MAX_QUANTITY + 1])
def test_impossible_quantities_are_refused(product, fes, details, quantity):
    with pytest.raises(ValidationError, match="between 1 and"):
        stock.record(product, fes, Kind.RECEIPT, quantity, details)


def test_largest_quantity_is_accepted(product, fes, details):
    stock.record(product, fes, Kind.RECEIPT, stock.MAX_QUANTITY, details)
    assert level(product, fes) == stock.MAX_QUANTITY


@pytest.mark.parametrize("kind", [Kind.ADJUSTMENT, Kind.TRANSFER_IN, Kind.TRANSFER_OUT])
def test_record_refuses_kinds_that_have_their_own_function(stocked, fes, details, kind):
    with pytest.raises(ValidationError, match=r"transfer\(\) or count\(\)"):
        stock.record(stocked, fes, kind, 1, details)


def test_movement_in_the_future_is_refused(product, fes, manager):
    details = stock.Details(manager, occurred_at=timezone.now() + timedelta(minutes=5))
    with pytest.raises(ValidationError, match="future"):
        stock.record(product, fes, Kind.RECEIPT, 1, details)


def test_transfer_moves_pieces_and_links_both_lines(stocked, fes, casa, details):
    out, into = stock.transfer(stocked, fes, casa, 4, details)
    assert (level(stocked, fes), level(stocked, casa)) == (6, 4)
    assert (out.quantity, into.quantity) == (-4, 4)
    assert out.transfer_id == into.transfer_id is not None
    assert out.occurred_at == into.occurred_at


def test_transfer_without_enough_stock_changes_nothing(stocked, fes, casa, details):
    with pytest.raises(stock.InsufficientStockError):
        stock.transfer(stocked, fes, casa, 11, details)
    assert level(stocked, fes) == 10
    assert not StockLevel.objects.filter(product=stocked, warehouse=casa).exists()


def test_transfer_to_the_same_place_is_refused(stocked, fes, details):
    with pytest.raises(ValidationError, match="two different"):
        stock.transfer(stocked, fes, fes, 1, details)


def test_count_records_the_difference(stocked, fes, details):
    movement = stock.count(stocked, fes, 7, details)
    assert movement is not None
    assert (movement.kind, movement.quantity, level(stocked, fes)) == (Kind.ADJUSTMENT, -3, 7)


def test_count_that_matches_records_nothing(stocked, fes, details):
    assert stock.count(stocked, fes, 10, details) is None
    assert StockMovement.objects.count() == 1


def test_count_needs_a_reason_and_a_possible_quantity(stocked, fes, manager, details):
    with pytest.raises(ValidationError, match="reason"):
        stock.count(stocked, fes, 7, stock.Details(manager, reason="  "))
    with pytest.raises(ValidationError, match="between 0 and"):
        stock.count(stocked, fes, -1, details)
    assert stock.count(stocked, fes, 0, details).balance_after == 0


def test_repeated_request_is_recorded_once(product, fes, manager):
    details = stock.Details(manager, request_key="scan-1")
    first = stock.record(product, fes, Kind.RECEIPT, 5, details)
    second = stock.record(product, fes, Kind.RECEIPT, 5, details)
    assert first.pk == second.pk
    assert level(product, fes) == 5


class TestLedgerIsImmutable:
    def test_through_the_model(self, stocked):
        movement = StockMovement.objects.get()
        movement.quantity = 99
        with pytest.raises(LedgerImmutableError):
            movement.save()
        with pytest.raises(LedgerImmutableError):
            movement.delete()

    def test_through_a_query(self, stocked):
        with pytest.raises(LedgerImmutableError):
            StockMovement.objects.update(quantity=99)
        with pytest.raises(LedgerImmutableError):
            StockMovement.objects.all().delete()

    @pytest.mark.parametrize(
        "sql",
        ["UPDATE inventory_stockmovement SET quantity = 99", "DELETE FROM inventory_stockmovement"],
    )
    def test_through_raw_sql(self, stocked, sql):
        with pytest.raises(DatabaseError, match="append only"), transaction.atomic():
            connection.cursor().execute(sql)
        assert StockMovement.objects.get().quantity == 10


def test_database_refuses_negative_stock_and_wrong_signs(stocked, fes, manager):
    with pytest.raises(IntegrityError), transaction.atomic():
        StockLevel.objects.update(quantity=-1)
    with pytest.raises(IntegrityError), transaction.atomic():
        StockMovement.objects.create(
            product=stocked,
            warehouse=fes,
            kind=Kind.SALE,
            quantity=1,
            balance_after=11,
            recorded_by=manager,
        )


def test_stock_card_shows_a_running_total(stocked, fes, casa, details):
    stock.record(stocked, fes, Kind.SALE, 3, details)
    stock.transfer(stocked, fes, casa, 2, details)
    assert [m.running for m in stock.stock_card(stocked, fes)] == [5, 7, 10]
    assert stock.stock_card(stocked).first().running == 7


def test_verify_ledger_finds_a_level_changed_behind_its_back(stocked, fes):
    assert stock.verify_ledger() == []
    StockLevel.objects.update(quantity=12)
    assert stock.verify_ledger() == [stock.LedgerMismatch(stocked.pk, fes.pk, 12, 10)]


@settings(
    max_examples=40, suppress_health_check=[HealthCheck.function_scoped_fixture], deadline=None
)
@given(
    steps=st.lists(
        st.tuples(st.sampled_from(["receipt", "sale", "return", "issue"]), st.integers(1, 30)),
        max_size=25,
    )
)
def test_any_sequence_matches_a_simple_model(make_product, fes, details, steps):
    product, expected = make_product(), 0
    for kind, quantity in steps:
        signed = quantity if kind in {"receipt", "return"} else -quantity
        if expected + signed < 0:
            with pytest.raises(stock.InsufficientStockError):
                stock.record(product, fes, Kind(kind), quantity, details)
        else:
            stock.record(product, fes, Kind(kind), quantity, details)
            expected += signed
    ledger = StockMovement.objects.filter(product=product).aggregate(t=Sum("quantity"))["t"] or 0
    assert ledger == expected
    assert sum(product.levels.values_list("quantity", flat=True)) == expected


@pytest.mark.slow
def test_ten_thousand_random_movements_keep_levels_equal_to_the_ledger(
    make_product, fes, casa, details
):
    rng = random.Random(20261228)  # noqa: S311
    products = [make_product() for _ in range(20)]
    recorded = refused = 0
    while recorded < 10_000:
        product, site = rng.choice(products), rng.choice([fes, casa])
        action = rng.choice(["receipt", "sale", "sale", "issue", "return", "transfer", "count"])
        quantity = rng.randint(1, 40)
        try:
            if action == "transfer":
                stock.transfer(product, site, casa if site == fes else fes, quantity, details)
                recorded += 2
            elif action == "count":
                recorded += stock.count(product, site, quantity, details) is not None
            else:
                stock.record(product, site, Kind(action), quantity, details)
                recorded += 1
        except stock.InsufficientStockError:
            refused += 1
    assert refused > 100
    assert stock.verify_ledger() == []
    assert not StockLevel.objects.filter(quantity__lt=0).exists()


def test_a_key_never_hides_another_movement(stocked, fes, casa, manager):
    details = stock.Details(manager, reason="Count", request_key="k")
    stock.record(stocked, fes, Kind.RECEIPT, 3, details)
    for other in (
        lambda: stock.record(stocked, fes, Kind.SALE, 3, details),
        lambda: stock.count(stocked, fes, 99, details),
        lambda: stock.transfer(stocked, fes, casa, 3, details),
    ):
        with pytest.raises(stock.RepeatedKeyError):
            other()
    assert StockLevel.objects.get(warehouse=fes).quantity == 13


def test_a_repeated_count_that_matched_changes_nothing(stocked, fes, manager):
    details = stock.Details(manager, reason="Count", request_key="k")
    assert stock.count(stocked, fes, 10, details) is None
    stock.record(stocked, fes, Kind.SALE, 2, stock.Details(manager))
    assert stock.count(stocked, fes, 10, details) is None
    assert StockLevel.objects.get(warehouse=fes).quantity == 8


def test_a_refused_request_can_be_sent_again(stocked, fes, manager):
    details = stock.Details(manager, request_key="k")
    with pytest.raises(stock.InsufficientStockError):
        stock.record(stocked, fes, Kind.SALE, 12, details)
    stock.record(stocked, fes, Kind.RECEIPT, 5, stock.Details(manager))
    assert stock.record(stocked, fes, Kind.SALE, 12, details).balance_after == 3
