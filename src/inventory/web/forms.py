"""Forms of the web pages. The rules of the stock itself live in the services."""

import uuid
from typing import Any

from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password

from inventory.models import Category, Product, Supplier, Warehouse
from inventory.services.permissions import Access, Role
from inventory.services.stock import MAX_QUANTITY, Kind

COUNT, TRANSFER = "count", "transfer"
MAX_PHOTO_BYTES = 5 * 2**20
MOVE_KINDS = (
    (Kind.RECEIPT, "Receive"),
    (Kind.SALE, "Sell"),
    (Kind.ISSUE, "Use internally"),
    (Kind.RETURN, "Return"),
    (TRANSFER, "Transfer"),
    (COUNT, "Count"),
)


class MovementForm(forms.Form):
    """One stock movement of one product."""

    kind = forms.ChoiceField(choices=MOVE_KINDS)
    warehouse = forms.ModelChoiceField(Warehouse.objects.none(), empty_label=None)
    target = forms.ModelChoiceField(
        Warehouse.objects.filter(is_active=True), required=False, label="To", empty_label=None
    )
    quantity = forms.IntegerField(min_value=0, max_value=MAX_QUANTITY)
    reason = forms.CharField(max_length=200, required=False)
    reference = forms.CharField(
        max_length=40, required=False, help_text="Invoice or delivery note, if there is one."
    )
    request_key = forms.CharField(max_length=64, widget=forms.HiddenInput)

    def __init__(self, access: Access, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # A repeated click or a repeated request sends the same key and is recorded once.
        self.initial.setdefault("request_key", uuid.uuid4().hex)
        allowed = Warehouse.objects.filter(pk__in=access.warehouse_ids)
        for name in ("warehouse", "target"):
            field = self.fields[name]
            assert isinstance(field, forms.ModelChoiceField)  # noqa: S101 - for the type checker
            field.queryset = allowed
        kinds = self.fields["kind"]
        assert isinstance(kinds, forms.ChoiceField)  # noqa: S101 - for the type checker
        kinds.choices = [
            (value, label)
            for value, label in MOVE_KINDS
            if (value != COUNT or access.adjusts_stock)
            and (value != TRANSFER or len(access.warehouse_ids) > 1)
        ]


class ProductForm(forms.ModelForm[Product]):
    """Catalogue data of a product. It has no quantity: stock changes through movements only."""

    class Meta:
        model = Product
        fields = [
            "name", "sku", "barcode", "category", "supplier", "description", "unit_cost",
            "sale_price", "lead_time_days", "min_order_qty", "pack_size", "photo", "is_active",
        ]  # fmt: skip
        labels = {"is_active": "Active", "photo": "Picture"}
        help_texts = {
            "barcode": "The number under the bars. It must be unique.",
            "is_active": "An inactive product keeps its history and disappears from planning.",
        }
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def clean_sku(self) -> str:
        """SKUs are written in capitals, so that BRG-1 and brg-1 are the same product."""
        return str(self.cleaned_data["sku"]).upper()

    def clean_photo(self) -> Any:
        """A picture of the catalogue does not need more than a few megabytes."""
        photo = self.cleaned_data["photo"]
        if photo and photo.size > MAX_PHOTO_BYTES:
            raise forms.ValidationError(
                f"Choose a picture of at most {MAX_PHOTO_BYTES // 2**20} MB."
            )
        return photo

    def clean(self) -> dict[str, Any]:
        """A scanned code must lead to one product: no SKU may equal the barcode of another."""
        data = super().clean() or self.cleaned_data
        others = Product.objects.exclude(pk=self.instance.pk)
        if (sku := data.get("sku")) and (other := others.filter(barcode=sku).first()):
            self.add_error("sku", f"This is the barcode of {other}.")
        if (code := data.get("barcode")) and (other := others.filter(sku__iexact=code).first()):
            self.add_error("barcode", f"This is the SKU of {other}.")
        return data


class SupplierForm(forms.ModelForm[Supplier]):
    """A supplier."""

    class Meta:
        model = Supplier
        fields = ["name", "code", "email", "lead_time_days", "lead_time_spread_days"]


class CategoryForm(forms.ModelForm[Category]):
    """A product family."""

    class Meta:
        model = Category
        fields = ["name", "description"]


class WarehouseForm(forms.ModelForm[Warehouse]):
    """A site."""

    class Meta:
        model = Warehouse
        fields = ["name", "code", "city", "is_active"]
        labels = {"is_active": "Active"}


class PersonForm(forms.ModelForm[User]):
    """A person, their role and, for operators, their warehouses."""

    role = forms.ChoiceField(choices=[(role.value, role.value) for role in Role])
    warehouses = forms.ModelMultipleChoiceField(
        Warehouse.objects.filter(is_active=True),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Only for operators: they record movements in these warehouses.",
    )
    password = forms.CharField(
        required=False,
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="At least 8 characters. Leave empty to keep the current one.",
    )

    class Meta:
        model = User
        fields = ["first_name", "last_name", "username", "email", "is_active"]
        labels = {"is_active": "Can sign in"}
        help_texts = {"username": "", "is_active": ""}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["first_name"].required = True
        self.fields["last_name"].required = True
        if self.instance.pk is None:
            self.fields["password"].required = True
            self.fields["password"].help_text = "At least 8 characters."

    def clean_password(self) -> str:
        """Apply the password rules."""
        password = str(self.cleaned_data["password"])
        if password:
            validate_password(password, self.instance)
        return password


class ImportForm(forms.Form):
    """A file to check."""

    file = forms.FileField(
        help_text="CSV or Excel, up to 5,000 rows.",
        widget=forms.ClearableFileInput(attrs={"accept": ".csv,.xlsx"}),
    )
    warehouse = forms.ModelChoiceField(
        Warehouse.objects.filter(is_active=True),
        empty_label=None,
        help_text="Quantities in the file are counted in this warehouse.",
    )
