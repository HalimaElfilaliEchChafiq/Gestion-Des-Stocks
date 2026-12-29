"""Who may open what. A visitor signs in, a person without the right gets 403 and not a loop."""

from collections.abc import Callable

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from inventory.models import ApiToken, AuditEntry, Product, Warehouse
from inventory.services.permissions import Access, Action, Role

PAGES = (
    "dashboard", "dashboard_activity", "product_list", "movement_list", "replenishment",
    "order_list", "insights", "insights_forecasts", "insights_unusual", "labels", "setup",
    "search", "assistant", "account",
)  # fmt: skip
RESTRICTED = {
    "scan": {"Operator", "Manager", "Admin"},
    "product_create": {"Manager", "Admin"},
    "import_list": {"Manager", "Admin"},
    "import_template": {"Manager", "Admin"},
    "audit": {"Manager", "Admin"},
    "people": {"Admin"},
    "people_new": {"Admin"},
}

Login = Callable[[User], Client]


@pytest.mark.parametrize("name", [*PAGES, *RESTRICTED])
def test_visitors_are_sent_to_the_login_page(client: Client, db: None, name: str) -> None:
    response = client.get(reverse(name))
    assert response.status_code == 302
    assert response["Location"].startswith("/login/?next=")


@pytest.mark.parametrize("role", ["Viewer", "Operator", "Manager", "Admin"])
def test_every_role_opens_its_pages(
    make_user: Callable[..., User], as_user: Login, stocked: Product, fes: Warehouse, role: str
) -> None:
    client = as_user(make_user(role, role.lower(), fes))
    for name in PAGES:
        assert client.get(reverse(name)).status_code == 200, name
    assert client.get(reverse("product_detail", args=[stocked.pk])).status_code == 200
    for name, allowed in RESTRICTED.items():
        expected = 200 if role in allowed else 403
        assert client.get(reverse(name)).status_code == expected, name


def test_a_viewer_gets_a_clear_403_and_no_login_loop(as_user: Login, viewer: User) -> None:
    response = as_user(viewer).get(reverse("product_create"))
    assert response.status_code == 403
    assert "You cannot open this page" in response.content.decode()


def test_a_viewer_sees_no_button_that_changes_something(
    as_user: Login, viewer: User, manager: User, stocked: Product
) -> None:
    address = reverse("product_detail", args=[stocked.pk])
    seen = as_user(viewer).get(address).content.decode()
    managed = as_user(manager).get(address).content.decode()
    for text in ("Receive", "Edit"):
        assert text not in seen
        assert text in managed


def test_a_person_without_a_role_is_refused(make_user: Callable[..., User], as_user: Login) -> None:
    assert as_user(make_user(None)).get("/").status_code == 403


def test_an_operator_only_moves_stock_in_assigned_warehouses(
    operator: User, fes: Warehouse, casa: Warehouse
) -> None:
    access = Access(operator)
    assert access.role is Role.OPERATOR
    assert access.can_move_in(fes.pk)
    assert not access.can_move_in(casa.pk)
    assert not access.can(Action.ADJUST_STOCK)


def test_a_closed_warehouse_accepts_nothing(operator: User, fes: Warehouse) -> None:
    fes.is_active = False
    fes.save()
    assert not Access(operator).can_move_in(fes.pk)


def test_sign_in_and_out(client: Client, viewer: User) -> None:
    page = client.post("/login/", {"username": "paul", "password": "a-long-pass-1"})
    assert page.status_code == 302
    assert AuditEntry.objects.get().action == "signed in"
    assert client.post("/logout/").status_code == 302
    assert client.get("/").status_code == 302


def test_guessing_a_password_is_slowed_down(client: Client, viewer: User) -> None:
    for _ in range(8):
        client.post("/login/", {"username": "paul", "password": "wrong"})
    page = client.post("/login/", {"username": "paul", "password": "a-long-pass-1"})
    assert "Too many attempts" in page.content.decode()


def test_the_login_page_does_not_forward_to_other_sites(client: Client, viewer: User) -> None:
    data = {"username": "paul", "password": "a-long-pass-1"}
    page = client.post("/login/?next=https://evil.example/", data)
    assert page["Location"] == "/"


def test_an_api_token_is_shown_once_and_stored_as_a_hash(as_user: Login, viewer: User) -> None:
    client = as_user(viewer)
    page = client.post("/account/", {"label": "Web shop"})
    token = page.context["new_token"]
    saved = ApiToken.objects.get()
    assert token in page.content.decode()
    assert token not in client.get("/account/").content.decode()
    assert token not in saved.digest
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/v1/warehouses", headers=headers).status_code == 200
    client.post(reverse("token_revoke", args=[saved.pk]))
    assert client.get("/api/v1/warehouses", headers=headers).status_code == 401


def test_nobody_closes_the_token_of_somebody_else(
    as_user: Login, viewer: User, manager: User
) -> None:
    as_user(viewer).post("/account/", {"label": "Web shop"})
    pk = ApiToken.objects.get().pk
    assert as_user(manager).post(reverse("token_revoke", args=[pk])).status_code == 404


def test_an_admin_manages_people(
    as_user: Login, make_user: Callable[..., User], fes: Warehouse
) -> None:
    admin = make_user("Admin", "admin")
    client = as_user(admin)
    data = {
        "first_name": "Ines", "last_name": "Marlow", "username": "ines", "is_active": "on",
        "role": "Operator", "warehouses": [fes.pk], "password": "a-long-pass-1",
    }  # fmt: skip
    assert client.post("/people/new/", data).status_code == 204
    ines = User.objects.get(username="ines")
    assert Access(ines).can_move_in(fes.pk)
    changed = client.post(f"/people/{ines.pk}/", data | {"role": "Viewer", "password": ""})
    assert changed.status_code == 204
    assert Access(User.objects.get(pk=ines.pk)).role is Role.VIEWER
    assert User.objects.get(pk=ines.pk).check_password("a-long-pass-1")
    entry = AuditEntry.objects.filter(action="changed").get()
    assert entry.changes["role"] == ["Operator", "Viewer"]


def test_a_new_password_is_recorded_and_closes_the_tokens(
    as_user: Login, make_user: Callable[..., User], viewer: User
) -> None:
    token = ApiToken.objects.create(user=viewer, label="Script", prefix="sp_x", digest="x")
    data = {
        "first_name": "Paul", "last_name": "Reed", "username": "paul", "is_active": "on",
        "role": "Viewer", "password": "another-pass-2",
    }  # fmt: skip
    answer = as_user(make_user("Admin")).post(f"/people/{viewer.pk}/", data)
    assert answer.status_code == 204
    token.refresh_from_db()
    assert token.revoked_at is not None
    changes = AuditEntry.objects.get(action="changed").changes
    assert (changes["password"], changes["tokens_revoked"]) == ("replaced", 1)


def test_an_admin_cannot_lock_themselves_out(
    as_user: Login, make_user: Callable[..., User]
) -> None:
    admin = make_user("Admin", "admin")
    data = {
        "first_name": "Alex", "last_name": "Haddon", "username": "admin", "is_active": "on",
        "role": "Viewer",
    }  # fmt: skip
    page = as_user(admin).post(f"/people/{admin.pk}/", data)
    assert page.status_code == 422
    assert "your own administrator access" in page.content.decode()


def test_weak_passwords_are_refused(as_user: Login, make_user: Callable[..., User]) -> None:
    client = as_user(make_user("Admin", "admin"))
    data = {
        "first_name": "New", "last_name": "Person", "username": "new", "is_active": "on",
        "role": "Viewer", "password": "12345678",
    }  # fmt: skip
    assert client.post("/people/new/", data).status_code == 422
    assert not User.objects.filter(username="new").exists()


def test_security_headers(client: Client, db: None) -> None:
    page = client.get("/login/")
    assert "script-src 'self';" in page["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in page["Content-Security-Policy"]
    assert page["X-Request-ID"]


def test_health_and_metrics(client: Client, db: None) -> None:
    assert client.get("/health/live/").json() == {"status": "ok"}
    assert client.get("/health/ready/").json()["status"] == "ok"
    assert client.get("/metrics/").status_code == 404
    page = client.get("/metrics/", headers={"Authorization": "Bearer metrics-token-for-tests"})
    assert b"stockpilot" in page.content


def test_the_component_page_is_for_development(as_user: Login, viewer: User) -> None:
    assert as_user(viewer).get("/components/").status_code == 404


def test_unknown_addresses(client: Client, as_user: Login, viewer: User) -> None:
    for visitor in (client, as_user(viewer)):
        page = visitor.get("/nothing-here/")
        assert page.status_code == 404
        assert "Nothing at this address" in page.content.decode()


def test_a_new_password_keeps_the_session_and_closes_the_tokens(
    viewer: User, as_user: Callable[[User], Client]
) -> None:
    viewer.set_password("old-password-48")
    viewer.save()
    client = as_user(viewer)
    client.post("/account/", {"label": "Web shop"})
    entry = {"new_password1": "harbour-crane-91", "new_password2": "harbour-crane-91"}
    assert client.post("/account/", {**entry, "old_password": "wrong"}).status_code == 422
    assert viewer.api_tokens.filter(revoked_at=None).count() == 1
    assert client.post("/account/", {**entry, "old_password": "old-password-48"}).status_code == 302
    viewer.refresh_from_db()
    assert viewer.check_password("harbour-crane-91")
    assert not viewer.api_tokens.filter(revoked_at=None).exists()
    assert client.get("/account/").status_code == 200
