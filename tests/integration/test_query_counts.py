"""The number of SQL queries of a page must not grow with the number of rows."""

from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from inventory.models import Category, Product, Warehouse
from inventory.services import stock

LIMITS = {
    "/": 6,
    "/setup/?tab=categories": 3,
    "/products/": 14,
    "/movements/": 8,
    "/replenishment/": 8,
    "/orders/": 6,
}


@pytest.fixture
def busy(
    planned: Product, make_product: Callable[..., Product], fes: Warehouse, manager: User
) -> None:
    for number in range(30):
        category = Category.objects.create(name=f"Category {number}")
        product = make_product(category=category)
        stock.record(product, fes, stock.Kind.RECEIPT, 5, stock.Details(manager))


@pytest.mark.parametrize("address", LIMITS)
@pytest.mark.usefixtures("busy")
def test_queries_per_page(as_user: Callable[[User], Client], viewer: User, address: str) -> None:
    client = as_user(viewer)
    client.get(address)
    with CaptureQueriesContext(connection) as queries:
        assert client.get(address).status_code == 200
    listing = "\n".join(q["sql"][:140] for q in queries.captured_queries)
    assert len(queries) <= LIMITS[address], listing
