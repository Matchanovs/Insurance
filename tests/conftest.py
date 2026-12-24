from datetime import date

import pytest
from django.test import Client

from apps.accounts.models import Role, User
from apps.policies.models import Product
from apps.tenants.context import tenant_context
from apps.tenants.management.commands.bootstrap_tenant import create_tenant

PASSWORD = "sinov-paroli-2026"


@pytest.fixture(autouse=True)
def _settings(settings, tmp_path):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
    from django.core.cache import cache

    from config.celery import app

    app.conf.task_always_eager = True
    app.conf.task_eager_propagates = True
    cache.clear()


class World:
    """One company with a user per role. `as_user` runs code the way a web request does."""

    def __init__(self, name):
        slug = name.lower().replace(" ", "")
        self.tenant, self.admin = create_tenant(name, "Admin Adminov", f"{slug}.admin", PASSWORD, [Role.ADMIN])
        self.tenant.address_cyrillic = "Тошкент ш., Намуна кўчаси, 1-уй"
        self.tenant.save()
        with tenant_context(self.tenant):
            Product.objects.update(rules_approved_date=date(2024, 1, 15), offer_approved_date=date(2024, 2, 1))
        for attr, role in (("specialist", Role.SPECIALIST), ("secretary", Role.SECRETARY),
                           ("member", Role.COMMITTEE), ("finance", Role.FINANCE), ("viewer", Role.VIEWER)):
            setattr(self, attr, User.objects.create_user(
                f"{slug}.{attr}", PASSWORD, self.tenant, full_name=f"{attr.title()} Xodimov", roles=[role],
                short_name_cyrillic="А.Ходимов", position_cyrillic="мутахассис"))

    def as_user(self, user, via="web"):
        return tenant_context(self.tenant, user, via, "10.0.0.1")

    def as_system(self):
        return tenant_context(self.tenant)

    def client(self, user):
        c = Client()
        c.force_login(user)
        return c


@pytest.fixture
def world(db):
    return World("Alfa Life")


@pytest.fixture
def other_world(db):
    return World("Beta Life")
