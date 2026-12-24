import uuid

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager
from django.contrib.postgres.fields import ArrayField
from django.db import models

from apps.tenants.context import require_tenant


class Role(models.TextChoices):
    ADMIN = "admin", "Administrator"
    SPECIALIST = "specialist", "Da'vo mutaxassisi"
    SECRETARY = "secretary", "Qo'mita kotibi"
    COMMITTEE = "committee_member", "Qo'mita a'zosi"
    FINANCE = "finance", "Moliya"
    VIEWER = "viewer", "Kuzatuvchi"


class UserManager(BaseUserManager):
    def get_by_natural_key(self, username):
        return self.get(username=username.strip().lower())

    def create_user(self, username, password, tenant, **extra):
        user = self.model(username=username.strip().lower(), tenant=tenant, **extra)
        user.set_password(password)
        user.save()
        return user


class User(AbstractBaseUser):
    """Staff of one insurer. `objects` is not limited to a tenant (login needs it); views use `in_tenant()`."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT, related_name="users")
    username = models.CharField(
        "Login", max_length=150, unique=True, error_messages={"unique": "Bu login band. Boshqasini tanlang."}
    )
    full_name = models.CharField("F.I.Sh.", max_length=200)
    short_name_cyrillic = models.CharField(
        "Qisqa ismi (kirillcha)", max_length=100, blank=True, help_text="Bayonnoma uchun, masalan: А.Умаров"
    )
    position_cyrillic = models.CharField("Lavozimi (kirillcha)", max_length=200, blank=True)
    roles = ArrayField(models.CharField(max_length=30, choices=Role.choices), verbose_name="Rollar", default=list)
    telegram_chat_id = models.BigIntegerField(null=True, blank=True, editable=False)
    is_active = models.BooleanField("Faol", default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    USERNAME_FIELD = "username"
    objects = UserManager()

    class Meta:
        ordering = ["full_name"]

    def __str__(self):
        return self.full_name

    @classmethod
    def in_tenant(cls):
        return cls.objects.filter(tenant=require_tenant())

    def has_role(self, *roles) -> bool:
        return self.is_active and any(r in self.roles for r in roles)

    @property
    def role_labels(self):
        return [Role(r).label for r in self.roles]
