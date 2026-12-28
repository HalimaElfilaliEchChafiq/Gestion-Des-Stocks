from collections.abc import Callable
from decimal import Decimal
from itertools import count
from typing import Any

import pytest
from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.db import connection
from django.test import Client

from inventory.models import Category, Product, Supplier, Warehouse, WarehouseAccess
from inventory.services import stock

_numbers = count(1)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if connection.vendor != "postgresql":
        for item in items:
            if "postgres" in item.keywords:
                item.add_marker(pytest.mark.skip(reason="needs PostgreSQL"))


@pytest.fixture
def fes(db: None) -> Warehouse:
    return Warehouse.objects.create(code="FES", name="Fès", city="Fès")


@pytest.fixture
def casa(db: None) -> Warehouse:
    return Warehouse.objects.create(code="CAS", name="Casablanca", city="Casablanca")


@pytest.fixture
def supplier(db: None) -> Supplier:
    return Supplier.objects.create(code="ATL", name="Atlas Bearings", lead_time_days=9)


@pytest.fixture
def category(db: None) -> Category:
    return Category.objects.create(name="Bearings")


@pytest.fixture
def make_product(supplier: Supplier, category: Category) -> Callable[..., Product]:
    def make(**values: Any) -> Product:
        n = next(_numbers)
        defaults = {
            "sku": f"BRG-{n:04d}",
            "barcode": f"2000000{n:05d}",
            "name": f"Ball bearing {n:04d}",
            "category": category,
            "supplier": supplier,
            "unit_cost": Decimal("12.50"),
            "sale_price": Decimal("19.90"),
        }
        return Product.objects.create(**{**defaults, **values})

    return make


@pytest.fixture
def product(make_product: Callable[..., Product]) -> Product:
    return make_product()


@pytest.fixture
def make_user(db: None) -> Callable[..., User]:
    def make(role: str | None, username: str | None = None, *sites: Warehouse) -> User:
        user = User.objects.create_user(
            username or f"user{next(_numbers)}", password="a-long-pass-1"
        )
        if role:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        for site in sites:
            WarehouseAccess.objects.create(user=user, warehouse=site)
        return user

    return make


@pytest.fixture
def manager(make_user: Callable[..., User]) -> User:
    return make_user("Manager", "nora")


@pytest.fixture
def operator(make_user: Callable[..., User], fes: Warehouse) -> User:
    return make_user("Operator", "sam", fes)


@pytest.fixture
def viewer(make_user: Callable[..., User]) -> User:
    return make_user("Viewer", "paul")


@pytest.fixture
def details(manager: User) -> stock.Details:
    return stock.Details(manager, reason="Test")


@pytest.fixture
def stocked(product: Product, fes: Warehouse, details: stock.Details) -> Product:
    """A product with 10 pieces in Fès."""
    stock.record(product, fes, stock.Kind.RECEIPT, 10, details)
    return product


@pytest.fixture
def as_user() -> Callable[[User], Client]:
    def login(user: User) -> Client:
        client = Client()
        client.force_login(user)
        return client

    return login


@pytest.fixture(autouse=True)
def empty_cache() -> None:
    """Counters of the login and of the API start at zero in every test."""
    cache.clear()
