import uuid

from django.db import models

from .context import current, require_tenant
from .managers import TenantManager


class BaseModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Tenant(BaseModel):
    name = models.CharField("Kompaniya nomi", max_length=200, unique=True)
    legal_name_cyrillic = models.CharField(
        "Yuridik nomi (kirillcha)", max_length=300, blank=True, help_text="Bayonnomada shunday yoziladi"
    )
    address_cyrillic = models.CharField("Yig'ilish manzili (kirillcha)", max_length=300, blank=True)
    city_cyrillic = models.CharField("Shahar (kirillcha)", max_length=100, blank=True, default="Тошкент шаҳри")
    settings = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class CrossTenantError(RuntimeError):
    """An object of one tenant was about to be saved with data of another."""


def tenant_file(instance, folder, suffix):
    """Storage name inside the company's own folder. Never uses the original file name: it may hold personal data."""
    return f"{instance.tenant_id or require_tenant().pk}/{folder}/{uuid.uuid4().hex}{suffix}"


class TenantModel(BaseModel):
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, editable=False, related_name="+")
    created_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, editable=False, related_name="+"
    )

    objects = TenantManager()
    all_tenants = models.Manager()

    class Meta:
        abstract = True

    def prepare_tenant(self):
        tenant = require_tenant()
        if self.tenant_id is None:
            self.tenant = tenant
        elif self.tenant_id != tenant.pk:
            raise CrossTenantError(f"{type(self).__name__} belongs to another tenant")
        if self._state.adding and self.created_by_id is None:
            actor = current().actor
            if actor is not None:
                self.created_by = actor
        # an object already loaded onto a foreign key must be from the same tenant
        for field in self._meta.concrete_fields:
            if field.is_relation and field.name != "tenant" and field.is_cached(self):
                other = field.get_cached_value(self)
                other_tenant = getattr(other, "tenant_id", None)
                if other_tenant is not None and other_tenant != self.tenant_id:
                    raise CrossTenantError(f"{type(self).__name__}.{field.name} belongs to another tenant")

    def save(self, *args, **kwargs):
        self.prepare_tenant()
        super().save(*args, **kwargs)


class Counter(TenantModel):
    """Per-tenant number sequences (claim codes, protocol numbers) without gaps or duplicates."""

    key = models.CharField(max_length=60)
    value = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "key"], name="counter_unique")]

    @classmethod
    def next(cls, key: str, start: int = 1) -> int:
        """Must run inside a transaction: the row stays locked until commit."""
        cls.objects.get_or_create(key=key)
        row = cls.objects.select_for_update().get(key=key)
        row.value = max(row.value + 1, start)
        row.save(update_fields=["value", "updated_at"])
        return row.value
