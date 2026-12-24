import re
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import ValidationError
from django.db import InternalError, connection, transaction
from django.test import Client
from django.urls import get_resolver

from apps.accounts.models import Role, User
from apps.accounts.services import save_user
from apps.audit.models import AuditLog
from apps.audit.services import record
from apps.core import crypto
from apps.tenants.context import TenantNotSet
from apps.tenants.models import Counter, CrossTenantError, TenantModel

from .conftest import PASSWORD

ROOT = Path(__file__).resolve().parent.parent


# --- encryption -----------------------------------------------------------------------------------------------
def test_encryption_roundtrip_and_rotation(settings):
    old = settings.FIELD_ENCRYPTION_KEYS[0]
    token = crypto.encrypt("31234567890123")
    assert "3123" not in token
    settings.FIELD_ENCRYPTION_KEYS = [Fernet.generate_key().decode(), old]
    assert crypto.decrypt(token) == "31234567890123"
    settings.FIELD_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(token)


# --- tenant isolation -----------------------------------------------------------------------------------------
def test_tenants_cannot_see_each_other(world, other_world):
    with world.as_system():
        mine = Counter.objects.create(key="a")
    with other_world.as_system():
        assert not Counter.objects.filter(pk=mine.pk).exists()
        assert Counter.objects.update(value=5) == 0
        with pytest.raises(CrossTenantError):
            mine.save()
    with world.as_system():
        assert Counter.objects.get().value == 0


@pytest.mark.parametrize("use", [
    lambda: list(Counter.objects.all()), lambda: Counter.objects.count(), lambda: Counter.objects.exists(),
    lambda: Counter.objects.update(value=1), lambda: Counter.objects.all().delete(), lambda: Counter.objects.first(),
    lambda: Counter.objects.create(key="x"), lambda: Counter.objects.bulk_create([Counter(key="x")]),
    lambda: Counter.objects.values_list("key")[0], lambda: list(Counter.objects.iterator()),
    lambda: list(User.objects.filter(pk__in=Counter.objects.values("created_by"))),
])
def test_without_a_tenant_nothing_is_read_or_written(db, use):
    with pytest.raises(TenantNotSet):
        use()


def test_every_table_is_isolated():
    from django.apps import apps

    allowed = {"Tenant", "User", "AuditLog"}
    for model in apps.get_models():
        if model.__module__.startswith("apps.") and model.__name__ not in allowed:
            assert issubclass(model, TenantModel), f"{model.__name__} has no tenant"


def test_views_never_use_unscoped_managers():
    for path in (ROOT / "apps").rglob("*.py"):
        if path.name in ("views.py", "forms.py", "crud.py", "tools.py", "access.py"):
            text = path.read_text()
            assert "all_tenants" not in text, path
            assert not re.search(r"get_object_or_404\(User\b(?!\.in_tenant)", text), path
            if "accounts" not in str(path):
                assert not re.search(r"User\.objects(?!\.none\(\))", text), path


def test_every_page_needs_login(db):
    # the webhook checks Telegram's secret header, /mcp a bearer token; both have their own tests
    public = {"login", "healthz", "logout", "webhook", "mcp"}

    def walk(patterns, prefix=""):
        for p in patterns:
            if hasattr(p, "url_patterns"):
                yield from walk(p.url_patterns, prefix + str(p.pattern))
            else:
                yield prefix + str(p.pattern), p.name

    client = Client()
    count = 0
    for route, name in walk(get_resolver().url_patterns):
        if name in public:
            continue
        url = "/" + re.sub(r"<uuid:\w+>", "00000000-0000-0000-0000-000000000000", route)
        url = re.sub(r"<int:\w+>", "1", re.sub(r"<(?:str:|slug:|path:)?\w+>", "x", url))
        for method in (client.get, client.post):
            response = method(url)
            assert response.status_code == 302 and "/login/" in response["Location"], (url, response.status_code)
        count += 1
    assert count > 10


# --- login and audit ------------------------------------------------------------------------------------------
def test_login_shows_dashboard_and_is_audited(world):
    client = Client()
    response = client.post("/login/", {"username": " Alfalife.ADMIN ", "password": PASSWORD}, follow=True)
    assert response.status_code == 200 and "Bosh sahifa" in response.content.decode()
    with world.as_system():
        entry = AuditLog.objects.get(action="auth.login")
        assert (entry.actor, entry.via, entry.ip) == (world.admin, "web", "127.0.0.1")
    assert "Tizimga kirdi" in client.get("/audit/").content.decode()
    client.post("/logout/")
    assert client.get("/").status_code == 302


def test_login_is_locked_after_five_wrong_passwords(world):
    client = Client()
    for _ in range(5):
        assert client.post("/login/", {"username": "alfalife.admin", "password": "x"}).status_code == 200
    r = client.post("/login/", {"username": "alfalife.admin", "password": PASSWORD})
    assert r.status_code == 429
    with world.as_system():
        assert AuditLog.objects.filter(action="auth.login_failed").count() == 5


def test_audit_log_cannot_be_changed(world):
    with world.as_user(world.admin):
        entry = record("auth.login", world.admin)
        with pytest.raises(TypeError):
            entry.save()
        with pytest.raises(TypeError):
            entry.delete()
    for sql in ("UPDATE audit_auditlog SET action='x'", "DELETE FROM audit_auditlog"):
        with pytest.raises(InternalError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql)


def test_menu_and_pages_follow_roles(world):
    assert "Sozlamalar" in world.client(world.admin).get("/").content.decode()
    client = world.client(world.specialist)
    assert "Sozlamalar" not in client.get("/").content.decode()
    for url in ("/settings/", "/users/", "/audit/", "/settings/changes/"):
        assert client.get(url).status_code == 403


def test_user_management(world, other_world):
    client = world.client(world.admin)
    data = {"full_name": "Yangi Xodim", "username": "Yangi", "password": "juda-uzun-parol-1", "roles": ["finance"],
            "is_active": "on"}
    assert client.post("/users/new/", data).status_code == 302
    user = User.objects.get(username="yangi")
    assert user.tenant == world.tenant and user.roles == ["finance"]
    assert client.get(f"/users/{other_world.admin.pk}/").status_code == 404
    with world.as_system():
        entry = AuditLog.objects.get(action="user.created", object_id=str(user.pk))
        assert "juda-uzun" not in str(entry.after)


def test_last_admin_cannot_be_removed(world):
    with world.as_user(world.admin):
        same_user = User.objects.get(pk=world.admin.pk)
        same_user.roles = [Role.VIEWER]
        with pytest.raises(ValidationError):
            save_user(same_user)


def test_admin_two_step_login(world, settings):
    from django_otp.oath import TOTP
    from django_otp.plugins.otp_totp.models import TOTPDevice

    settings.REQUIRE_ADMIN_2FA = True
    assert world.client(world.specialist).get("/").status_code == 200
    client = world.client(world.admin)
    assert client.get("/users/")["Location"] == "/two-factor/"
    assert "QR" in client.get("/two-factor/").content.decode()
    device = TOTPDevice.objects.get(user=world.admin)
    assert client.post("/two-factor/", {"code": "000000"}).status_code == 200
    assert client.get("/users/").status_code == 302
    TOTPDevice.objects.update(throttling_failure_count=0, throttling_failure_timestamp=None)
    code = f"{TOTP(device.bin_key).token():06d}"
    assert client.post("/two-factor/", {"code": code}).status_code == 302
    assert client.get("/users/").status_code == 200


# --- versioned configuration ----------------------------------------------------------------------------------
def test_settings_change_is_reviewed_approved_and_rolled_back(world):
    from apps.configuration.models import ConfigChange, ConfigVersion
    from apps.configuration.schema import all_settings, get_setting

    client = world.client(world.admin)
    with world.as_system():
        data = {k: v for k, v in all_settings().items() if v is not False}
    r = client.post("/settings/settings/", {**data, "reminder_days": 7})
    with world.as_system():
        change = ConfigChange.objects.get()
        assert get_setting("reminder_days") == 3
    page = client.get(r["Location"])
    assert "Eslatma oralig" in page.content.decode()
    decide = f"/settings/changes/{change.pk}/decide/"
    client.post(decide, {"decision": "approve", "fingerprint": "eskirgan"})
    world.tenant.refresh_from_db()
    assert world.tenant.settings == {}
    client.post(decide, {"decision": "approve", "fingerprint": page.context["fingerprint"]})
    world.tenant.refresh_from_db()
    with world.as_system():
        assert get_setting("reminder_days") == 7
        first = ConfigVersion.objects.get(number=1)
    client.post(f"/settings/versions/{first.pk}/rollback/")
    world.tenant.refresh_from_db()
    with world.as_system():
        assert get_setting("reminder_days") == 3
        assert ConfigVersion.objects.count() == 3


def test_invalid_settings_are_refused(world):
    from apps.configuration.services import propose

    with world.as_user(world.admin):
        for patch in ({"reminder_days": 0}, {"reminder_days": "3"}, {"xyz": 1}, {"protocol_number_format": "ABC"},
                      {"reminder_days": 3}):
            with pytest.raises(ValidationError):
                propose("settings", patch)


# --- outbox ---------------------------------------------------------------------------------------------------
def test_outbox_retries_and_runs_once(world, django_capture_on_commit_callbacks):
    from apps.events import services
    from apps.events.models import OutboxEvent

    calls = []

    @services.handles("test.event")
    def handler(event):
        calls.append(event.payload)
        if len(calls) == 1:
            raise services.RetryLater

    with django_capture_on_commit_callbacks(execute=True), world.as_system():
        services.emit("test.event", n=1)
    assert len(calls) == 1
    with world.as_system():
        event = OutboxEvent.objects.get()
        assert event.processed_at is None and event.last_error == "RetryLater"
        OutboxEvent.objects.update(available_at=event.created_at)
    assert services.process_one() and not services.process_one()
    assert len(calls) == 2


def test_health_check_works_with_server_settings():
    """The container asks itself by address, while ALLOWED_HOSTS only names the public site."""
    import os
    import subprocess
    import sys

    code = ("import django; django.setup(); from django.conf import settings; from django.test import RequestFactory;"
            "print(settings.DEBUG, RequestFactory(HTTP_HOST='127.0.0.1:8000').get('/healthz').get_host())")
    env = {**os.environ, "DEBUG": "0", "ALLOWED_HOSTS": "claims.example.uz", "SECRET_KEY": "x" * 50,
           "FIELD_ENCRYPTION_KEY": "x", "DJANGO_SETTINGS_MODULE": "config.settings"}
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=30)  # noqa: S603
    assert done.stdout.strip() == "False 127.0.0.1:8000", done.stderr[-500:]
