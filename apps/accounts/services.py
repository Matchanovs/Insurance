from django.core.exceptions import ValidationError
from django.db import transaction

from apps.audit.services import record, snapshot
from apps.tenants.context import current, require_tenant

from .models import Role, User
from .permissions import check_role

FIELDS = ["full_name", "username", "roles", "short_name_cyrillic", "position_cyrillic", "is_active"]


@transaction.atomic
def save_user(user: User, password: str | None = None) -> User:
    actor = current().actor
    check_role(actor, Role.ADMIN)
    adding = user._state.adding
    tenant = require_tenant()
    if adding:
        user.tenant = tenant
        before = None
    else:
        # locks all admins so two of them cannot remove each other at the same moment
        list(User.in_tenant().select_for_update().filter(roles__contains=[Role.ADMIN]))
        before = snapshot(User.in_tenant().get(pk=user.pk), FIELDS)
        others = User.in_tenant().filter(is_active=True, roles__contains=[Role.ADMIN]).exclude(pk=user.pk)
        if not (user.is_active and Role.ADMIN in user.roles) and Role.ADMIN in before["roles"] and not others.exists():
            raise ValidationError("Kamida bitta faol administrator qolishi kerak.")
    if password:
        user.set_password(password)
    user.save()
    after = snapshot(user, FIELDS)
    if password and not adding:
        after["password"] = "o'zgartirildi"  # noqa: S105
    record("user.created" if adding else "user.updated", user, before=before, after=after)
    return user
