from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from inventory.models import AuditEntry, StockLevel, StockMovement, Supplier
from inventory.services import purchasing

Status = purchasing.Status


@pytest.fixture
def order(make_product, supplier, fes, manager):
    return purchasing.create_order(supplier, fes, {make_product(): 10, make_product(): 4}, manager)


def test_draft_has_a_number_lines_and_an_audit_entry(order):
    assert order.number.startswith("PO-0")
    assert order.status == Status.DRAFT
    assert order.total == 14 * order.lines.first().unit_cost
    assert AuditEntry.objects.get().action == "created"


def test_order_needs_lines_right_supplier_and_real_quantities(product, supplier, fes, manager):
    other = Supplier.objects.create(code="X", name="Other")
    with pytest.raises(ValidationError, match="at least one product"):
        purchasing.create_order(supplier, fes, {}, manager)
    with pytest.raises(ValidationError, match="not supplied by"):
        purchasing.create_order(other, fes, {product: 1}, manager)
    with pytest.raises(ValidationError, match="at least 1"):
        purchasing.create_order(supplier, fes, {product: 0}, manager)


def test_draft_quantity_can_change_until_it_is_sent(order, manager):
    first, second = order.lines.all()
    purchasing.set_quantity(first, 25, manager)
    purchasing.set_quantity(second, 0, manager)
    assert list(order.lines.values_list("quantity_ordered", flat=True)) == [25]
    purchasing.send_order(order, manager)
    with pytest.raises(ValidationError, match="Only a draft"):
        purchasing.set_quantity(first, 3, manager)


def test_sending_sets_the_expected_date_from_the_longest_lead_time(order, manager):
    slow = order.lines.first().product
    slow.lead_time_days = 21
    slow.save()
    sent = purchasing.send_order(order, manager)
    assert sent.expected_on == timezone.localdate() + timedelta(days=21)
    assert not sent.is_late(timezone.localdate())
    assert sent.is_late(timezone.localdate() + timedelta(days=22))
    with pytest.raises(ValidationError, match="Only a draft"):
        purchasing.send_order(order, manager)


def test_partial_delivery_keeps_the_rest_open(order, fes, manager):
    purchasing.send_order(order, manager)
    first, second = order.lines.all()
    purchasing.receive_lines(order, {first.pk: 6, second.pk: 0}, manager)
    order.refresh_from_db()
    assert order.status == Status.PARTIAL
    open_now = purchasing.open_quantities()
    assert open_now[(first.product_id, fes.pk)] == first.quantity_ordered - 6
    assert StockLevel.objects.get(product=first.product).quantity == 6
    assert StockMovement.objects.get().reference == order.number

    rest = {line.pk: line.quantity_open for line in order.lines.all()}
    purchasing.receive_lines(order, rest, manager)
    order.refresh_from_db()
    assert order.status == Status.RECEIVED
    assert order.closed_at is not None
    assert purchasing.open_quantities() == {}


def test_too_much_unknown_or_empty_deliveries_are_refused(order, manager):
    line = order.lines.first()
    with pytest.raises(ValidationError, match="Only a sent order"):
        purchasing.receive_lines(order, {line.pk: 1}, manager)
    purchasing.send_order(order, manager)
    for quantities, message in (
        ({line.pk: line.quantity_ordered + 1}, "at most"),
        ({line.pk: -1}, "at most"),
        ({line.pk: 0}, "at least one line"),
        ({999_999: 1}, "Unknown order lines"),
    ):
        with pytest.raises(ValidationError, match=message):
            purchasing.receive_lines(order, quantities, manager)
    assert StockMovement.objects.count() == 0


def test_closed_order_cannot_be_cancelled_again(order, manager):
    assert purchasing.cancel_order(order, manager).status == Status.CANCELLED
    with pytest.raises(ValidationError, match="already closed"):
        purchasing.cancel_order(order, manager)
