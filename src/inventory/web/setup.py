"""Suppliers, categories, warehouses, people and the audit log."""

from typing import Any

from django.contrib.auth.models import Group, User
from django.db import transaction
from django.db.models import Count, Model, Prefetch, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from inventory.models import AuditEntry, Category, Supplier, Warehouse, WarehouseAccess
from inventory.services import audit
from inventory.services.permissions import Action, Role
from inventory.web.common import (
    AppRequest,
    as_date,
    as_id,
    dialog,
    is_partial,
    page,
    paginate,
    toast,
)
from inventory.web.forms import CategoryForm, PersonForm, SupplierForm, WarehouseForm

KINDS: dict[str, tuple[type[Model], Any, Action]] = {
    "supplier": (Supplier, SupplierForm, Action.MANAGE_CATALOGUE),
    "category": (Category, CategoryForm, Action.MANAGE_CATALOGUE),
    "warehouse": (Warehouse, WarehouseForm, Action.MANAGE_PEOPLE),
}


@page()
def overview(request: AppRequest) -> HttpResponse:
    """Suppliers, categories and warehouses on one page."""
    active = Count("products", filter=Q(products__is_active=True))
    context = {
        "tab": request.GET.get("tab", "suppliers"),
        "suppliers": Supplier.objects.annotate(product_count=active),
        "categories": Category.objects.annotate(product_count=active),
        "warehouses": Warehouse.objects.annotate(
            product_count=Count("levels", filter=Q(levels__quantity__gt=0))
        ),
    }
    template = "setup/_tables.html" if is_partial(request) else "setup/overview.html"
    return render(request, template, context)


@page()
def edit(request: AppRequest, kind: str, pk: int | None = None) -> HttpResponse:
    """Dialog for one supplier, category or warehouse."""
    if kind not in KINDS:
        raise Http404
    model, form_class, action = KINDS[kind]
    request.access.require(action)
    instance = get_object_or_404(model, pk=pk) if pk else None
    before = audit.snapshot(instance, form_class.Meta.fields) if instance else {}
    form = form_class(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            saved = form.save()
            changes = audit.difference(before, audit.snapshot(saved, form_class.Meta.fields))
            audit.record(
                request.user, "changed" if pk else "created", saved, changes if pk else None
            )
        return toast(HttpResponse(status=204), f"{saved} saved.", "setup-changed", "close-dialog")
    context = {"form": form, "kind": kind, "instance": instance}
    return dialog(request, "setup/_edit.html", context, invalid=request.method == "POST")


def _people() -> Any:
    access = Prefetch("warehouse_access", WarehouseAccess.objects.select_related("warehouse"))
    return User.objects.prefetch_related("groups", access).order_by("first_name", "username")


def _role(person: User) -> str:
    """Role shown on the page. An account made with `createsuperuser` may do everything."""
    if person.is_superuser:
        return Role.ADMIN
    return next((group.name for group in person.groups.all()), "")


@page(Action.MANAGE_PEOPLE)
def people(request: AppRequest) -> HttpResponse:
    """People and their roles."""
    rows = [
        {
            "person": person,
            "role": _role(person) or "No role",
            "warehouses": [a.warehouse.name for a in person.warehouse_access.all()],
        }
        for person in _people()
    ]
    roles = {
        Role.ADMIN: "Everything, including people and warehouses.",
        Role.MANAGER: "Catalogue, orders, imports and stock in every warehouse.",
        Role.OPERATOR: "Movements in the assigned warehouses.",
        Role.VIEWER: "Reading and exporting.",
    }
    template = "setup/_people.html" if is_partial(request) else "setup/people.html"
    return render(request, template, {"rows": rows, "roles": roles.items()})


def _save_person(form: PersonForm, actor: User, *, is_new: bool) -> User:
    before = {} if is_new else _describe(User.objects.get(pk=form.instance.pk))
    person = form.save(commit=False)
    if form.cleaned_data["password"]:
        person.set_password(form.cleaned_data["password"])
    if form.cleaned_data["role"] != Role.ADMIN:
        # Otherwise an account made with `createsuperuser` would keep every right.
        person.is_superuser = person.is_staff = False
    person.save()
    person.groups.set([Group.objects.get_or_create(name=form.cleaned_data["role"])[0]])
    WarehouseAccess.objects.filter(user=person).delete()
    if form.cleaned_data["role"] == Role.OPERATOR:
        WarehouseAccess.objects.bulk_create(
            WarehouseAccess(user=person, warehouse=site) for site in form.cleaned_data["warehouses"]
        )
    changes: dict[str, Any] = dict(audit.difference(before, _describe(person)))
    if form.cleaned_data["password"] and not is_new:
        changes |= {"password": "replaced"}
        # Whoever knew the old password may also hold a token.
        changes["tokens_revoked"] = person.api_tokens.filter(revoked_at=None).update(
            revoked_at=timezone.now()
        )
    audit.record(actor, "created" if is_new else "changed", person, {} if is_new else changes)
    return person


def _describe(person: User) -> dict[str, Any]:
    fields = ("username", "first_name", "last_name", "email", "is_active")
    return audit.snapshot(person, fields) | {
        "role": ", ".join(person.groups.values_list("name", flat=True)),
        "warehouses": ", ".join(
            person.warehouse_access.order_by("warehouse__name").values_list(
                "warehouse__name", flat=True
            )
        ),
    }


@page(Action.MANAGE_PEOPLE)
def person(request: AppRequest, pk: int | None = None) -> HttpResponse:
    """Dialog for one person."""
    instance = get_object_or_404(_people(), pk=pk) if pk else None
    initial = {}
    if instance:
        initial = {
            "role": _role(instance) or Role.VIEWER,
            "warehouses": [a.warehouse_id for a in instance.warehouse_access.all()],
        }
    form = PersonForm(request.POST or None, instance=instance, initial=initial)
    if request.method == "POST" and form.is_valid():
        own = instance is not None and instance.pk == request.user.pk
        if own and (not form.cleaned_data["is_active"] or form.cleaned_data["role"] != Role.ADMIN):
            form.add_error(None, "You cannot remove your own administrator access.")
        else:
            with transaction.atomic():
                saved = _save_person(form, request.user, is_new=instance is None)
            text = f"{saved.get_full_name()} saved."
            return toast(HttpResponse(status=204), text, "setup-changed", "close-dialog")
    context = {"form": form, "instance": instance, "kind": "person"}
    return dialog(request, "setup/_person.html", context, invalid=request.method == "POST")


@page(Action.VIEW_AUDIT)
def audit_log(request: AppRequest) -> HttpResponse:
    """Who changed what, outside the stock ledger."""
    params = request.GET
    entries = AuditEntry.objects.select_related("actor")
    if not params.get("sign_ins"):
        entries = entries.exclude(action="signed in")
    if (kind := params.get("type", "")) != "":
        entries = entries.filter(object_type=kind)
    if (person_id := as_id(params.get("person", ""))) is not None:
        entries = entries.filter(actor=person_id)
    for name, lookup in (("from", "at__date__gte"), ("to", "at__date__lte")):
        if moment := as_date(params.get(name, "")):
            entries = entries.filter(**{lookup: moment})
    if text := request.GET.get("q", "").strip():
        entries = entries.filter(object_label__icontains=text)
    context: dict[str, Any] = {"results": paginate(request, entries, 50)}
    if is_partial(request):
        return render(request, "setup/_audit.html", context)
    context["types"] = (
        AuditEntry.objects.order_by("object_type").values_list("object_type", flat=True).distinct()
    )
    context["people"] = User.objects.filter(audit_entries__isnull=False).distinct()
    return render(request, "setup/audit.html", context)
