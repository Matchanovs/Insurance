import hashlib
import secrets
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role
from apps.audit.services import record
from apps.tenants.context import current

from .models import ApiToken

PREFIX = "cos_"
DAYS = 180


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


@transaction.atomic
def create_token(name, scopes) -> tuple[ApiToken, str]:
    """The token itself is returned once and never stored."""
    user = current().actor
    if not scopes or set(scopes) - set(ApiToken.Scope.values):
        raise ValidationError("Ruxsat turini tanlang.")
    if ApiToken.Scope.CONFIG in scopes and not user.has_role(Role.ADMIN):
        raise ValidationError("Sozlama ruxsatini faqat administrator olishi mumkin.")
    raw = PREFIX + secrets.token_urlsafe(32)
    token = ApiToken.objects.create(user=user, name=name, token_hash=_digest(raw), prefix=raw[:8],
                                    scopes=list(scopes), expires_at=timezone.now() + timedelta(days=DAYS))
    record("token.created", token, after={"scopes": list(scopes)})
    return token, raw


@transaction.atomic
def revoke_token(token):
    token.revoked_at = timezone.now()
    token.save()
    record("token.revoked", token)


def authenticate(raw: str) -> ApiToken | None:
    if not raw.startswith(PREFIX):
        return None
    now = timezone.now()
    token = ApiToken.all_tenants.select_related("user__tenant", "tenant").filter(
        token_hash=_digest(raw), revoked_at=None, expires_at__gt=now, user__is_active=True,
        tenant__is_active=True).first()
    if token:
        ApiToken.all_tenants.filter(pk=token.pk).update(last_used_at=now)
    return token
