from django.contrib.postgres.fields import ArrayField
from django.db import models

from apps.tenants.models import TenantModel


class ApiToken(TenantModel):
    class Scope(models.TextChoices):
        WORK = "work", "Ish (da'volarni ko'rish, izoh, eslatma taklifi)"
        CONFIG = "config", "Sozlama (o'zgarish taklif qilish, faqat administrator)"

    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="+")
    name = models.CharField("Nomi", max_length=100)
    token_hash = models.CharField(max_length=64, unique=True)
    prefix = models.CharField(max_length=12)
    scopes = ArrayField(models.CharField(max_length=20, choices=Scope.choices))
    expires_at = models.DateTimeField(null=True)
    last_used_at = models.DateTimeField(null=True)
    revoked_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name
