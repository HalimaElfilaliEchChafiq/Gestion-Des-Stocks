"""Rights, audit trail, imports, API tokens and assistant history."""

from typing import Any

from django.conf import settings
from django.db import models
from django.utils import timezone

from .catalogue import Warehouse


class WarehouseAccess(models.Model):
    """Gives an operator the right to record movements in one warehouse."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="warehouse_access"
    )
    warehouse = models.ForeignKey(Warehouse, on_delete=models.CASCADE, related_name="access")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "warehouse"], name="one_access_per_site")
        ]

    def __str__(self) -> str:
        return f"{self.user_id} -> {self.warehouse_id}"


class AuditEntry(models.Model):
    """Who changed what, outside the stock ledger."""

    at = models.DateTimeField(default=timezone.now, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="audit_entries"
    )
    action = models.CharField(max_length=40)
    object_type = models.CharField(max_length=40)
    object_id = models.CharField(max_length=40, blank=True)
    object_label = models.CharField(max_length=160, blank=True)
    changes = models.JSONField(default=dict)

    class Meta:
        ordering = ["-at", "-pk"]
        verbose_name_plural = "audit entries"
        indexes = [models.Index(fields=["-at", "-id"], name="audit_time_idx")]

    def __str__(self) -> str:
        return f"{self.action} {self.object_label}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Insert once; refuse any later change."""
        if not self._state.adding:
            raise RuntimeError("Audit entries cannot be changed.")
        super().save(*args, **kwargs)


class ImportBatch(models.Model):
    """An uploaded file, checked first and applied only after confirmation."""

    class Status(models.TextChoices):
        """State of the file."""

        PREVIEW = "preview", "Waiting for confirmation"
        APPLIED = "applied", "Applied"
        DISCARDED = "discarded", "Discarded"

    fingerprint = models.CharField(max_length=64, help_text="SHA-256 of the rows.")
    file_name = models.CharField(max_length=160)
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="imports")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PREVIEW)
    rows = models.JSONField(help_text="Every row with its cleaned values and its errors.")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="imports"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["fingerprint", "warehouse"],
                condition=models.Q(status="applied"),
                name="import_applied_once",
            )
        ]

    def __str__(self) -> str:
        return self.file_name


class ApiToken(models.Model):
    """Access to the REST API. Only a hash of the token is stored."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="api_tokens"
    )
    label = models.CharField(max_length=60)
    prefix = models.CharField(max_length=12)
    digest = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.label} ({self.prefix})"


class AssistantTurn(models.Model):
    """A question, the tools that were called for it and the answer."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="assistant_turns"
    )
    question = models.CharField(max_length=500)
    answer = models.TextField()
    trace = models.JSONField(default=list, help_text="Tool calls with arguments and row counts.")
    model = models.CharField(max_length=80)
    seconds = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.question
