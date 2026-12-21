import uuid

from django.db import models

from apps.tenants.context import require_tenant
from apps.tenants.managers import TenantManager


class AuditLog(models.Model):
    """Append-only: rows cannot be changed or deleted, neither here nor in the database (trigger)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT, related_name="+")
    actor = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, related_name="+")
    via = models.CharField(max_length=20)
    action = models.CharField(max_length=60)
    object_type = models.CharField(max_length=60)
    object_id = models.CharField(max_length=64)
    object_label = models.CharField(max_length=200, blank=True)
    claim_id = models.UUIDField(null=True)  # the claim this entry belongs to, for its timeline
    before = models.JSONField(null=True)
    after = models.JSONField(null=True)
    ip = models.GenericIPAddressField(null=True)
    at = models.DateTimeField(auto_now_add=True)

    objects = TenantManager()

    class Meta:
        ordering = ["-at"]
        indexes = [
            models.Index(fields=["tenant", "-at"]),
            models.Index(fields=["claim_id", "-at"]),
        ]

    def prepare_tenant(self):
        if self.tenant_id is None:
            self.tenant = require_tenant()

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise TypeError("Audit log entries cannot be changed")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Audit log entries cannot be deleted")

    @property
    def title(self):
        from .labels import LABELS

        return LABELS.get(self.action, self.action)
