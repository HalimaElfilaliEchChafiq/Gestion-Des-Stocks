"""Sign in, profile and API tokens."""

import hashlib
import secrets
from typing import Any

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from inventory.models import ApiToken
from inventory.services import audit
from inventory.web.common import UNPROCESSABLE, AppRequest, page

MAX_FAILURES = 8
LOCK_SECONDS = 300
TOKEN_PREFIX = "sp_"  # noqa: S105 - not a secret
LABEL_LENGTH = 60


def client_address(request: HttpRequest) -> str:
    """Address of the visitor. Behind the HTTPS proxy it is the last one that the proxy added."""
    forwarded = request.headers.get("X-Forwarded-For", "")
    if settings.SECURE_PROXY_SSL_HEADER and forwarded:
        return forwarded.rsplit(",", 1)[-1].strip()
    return str(request.META.get("REMOTE_ADDR", ""))


class SignInForm(AuthenticationForm):
    """Slows down guessing: after some failures a name is refused for a few minutes."""

    def clean(self) -> dict[str, Any]:
        """Check the password unless the name is locked."""
        name = str(self.cleaned_data.get("username", "")).casefold()
        address = client_address(self.request) if self.request else ""
        key = f"login:{hashlib.sha256(f'{name}|{address}'.encode()).hexdigest()}"
        if cache.get(key, 0) >= MAX_FAILURES:
            raise forms.ValidationError("Too many attempts. Try again in five minutes.")
        try:
            data = super().clean()
        except forms.ValidationError:
            if not cache.add(key, 1, LOCK_SECONDS):
                cache.incr(key)
            raise
        cache.delete(key)
        return data


class SignIn(LoginView):
    """Login page."""

    template_name = "account/login.html"
    authentication_form = SignInForm
    redirect_authenticated_user = True


def digest(token: str) -> str:
    """Stored form of a token. It is long and random, so a plain hash is enough."""
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(request: AppRequest, label: str) -> str:
    """Create a token. The full text is shown once and never stored."""
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    saved = ApiToken.objects.create(
        user=request.user, label=label, prefix=token[:9], digest=digest(token)
    )
    audit.record(request.user, "created", saved)
    return token


@page()
def profile(request: AppRequest) -> HttpResponse:
    """Own rights, password and API tokens."""
    token = ""
    changing = "old_password" in request.POST
    password = PasswordChangeForm(request.user, request.POST if changing else None)
    password.fields["old_password"].widget.attrs.pop("autofocus", None)
    if changing and password.is_valid():
        password.save()
        request.user.api_tokens.filter(revoked_at=None).update(revoked_at=timezone.now())
        update_session_auth_hash(request, request.user)
        audit.record(request.user, "changed", request.user, {"password": "replaced"})
        messages.success(request, "Password changed. Your API tokens are closed.")
        return redirect("account")
    if request.method == "POST" and not changing:
        label = request.POST.get("label", "").strip()[:LABEL_LENGTH] or "API token"
        token = issue_token(request, label)
    context = {
        "tokens": request.user.api_tokens.filter(revoked_at=None),
        "new_token": token,
        "password": password,
        "sites": [a.warehouse for a in request.user.warehouse_access.select_related("warehouse")],
    }
    status = UNPROCESSABLE if password.errors else 200
    return render(request, "account/profile.html", context, status=status)


@page()
def revoke(request: AppRequest, pk: int) -> HttpResponse:
    """Close a token."""
    token = get_object_or_404(ApiToken, pk=pk, user=request.user, revoked_at=None)
    if request.method == "POST":
        token.revoked_at = timezone.now()
        token.save(update_fields=["revoked_at"])
        audit.record(request.user, "revoked", token)
        messages.success(request, f"{token.label} no longer works.")
    return redirect("account")


def owner_of(request: HttpRequest, token: str) -> ApiToken | None:
    """Valid token for this text, if any."""
    found = (
        ApiToken.objects.select_related("user")
        .filter(digest=digest(token), revoked_at=None, user__is_active=True)
        .first()
    )
    if found:
        ApiToken.objects.filter(pk=found.pk).update(last_used_at=timezone.now())
    return found
