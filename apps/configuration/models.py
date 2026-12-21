from django.db import models

from apps.tenants.models import TenantModel


class ConfigChange(TenantModel):
    """A proposed configuration change. Nothing takes effect until an administrator approves it."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Kutilmoqda"
        APPROVED = "approved", "Tasdiqlangan"
        REJECTED = "rejected", "Rad etilgan"

    section = models.CharField(max_length=40)
    patch = models.JSONField()  # JSON merge patch (RFC 7396)
    summary = models.CharField(max_length=300, blank=True)
    via = models.CharField(max_length=20, default="web")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    decided_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, related_name="+")
    decided_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.section}: {self.summary or self.get_status_display()}"


class ConfigVersion(TenantModel):
    section = models.CharField(max_length=40)
    number = models.PositiveIntegerField()
    data = models.JSONField()
    change = models.ForeignKey(ConfigChange, on_delete=models.PROTECT, null=True, related_name="+")

    class Meta:
        ordering = ["-number"]
        constraints = [models.UniqueConstraint(fields=["tenant", "section", "number"], name="config_version_unique")]
