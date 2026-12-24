from django.db import models

from apps.tenants.models import TenantModel


class OutboxEvent(TenantModel):
    """Side effects are written in the same transaction as the change and carried out afterwards by a worker."""

    type = models.CharField(max_length=60)
    payload = models.JSONField(default=dict)
    processed_at = models.DateTimeField(null=True)
    available_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=300, blank=True)
    failed = models.BooleanField(default=False)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["available_at"], condition=models.Q(processed_at=None, failed=False),
                                name="outbox_waiting")]


class Notification(TenantModel):
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="+")
    text = models.CharField(max_length=300)
    url = models.CharField(max_length=300, blank=True)
    read_at = models.DateTimeField(null=True)
    event = models.ForeignKey(OutboxEvent, on_delete=models.SET_NULL, null=True, related_name="+")

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["event", "user"], name="notification_once_per_event"),
        ]
