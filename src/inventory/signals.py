"""Writes sign-ins to the audit trail."""

from typing import Any

from django.contrib.auth.models import User
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

from inventory.services import audit


@receiver(user_logged_in)
def record_sign_in(sender: type[User], user: User, **kwargs: Any) -> None:
    """Add one entry per sign-in."""
    audit.record(user, "signed in", user)
