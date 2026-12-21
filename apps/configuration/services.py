import hashlib
import json

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role
from apps.accounts.permissions import check_role
from apps.audit.services import record
from apps.tenants.context import current, require_tenant
from apps.tenants.models import Tenant

from .models import ConfigChange, ConfigVersion
from .sections import diff_rows, get_section, make_patch, merge_patch


def fingerprint(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _validated(section, patch):
    if not isinstance(patch, dict):
        raise ValidationError("O'zgarish JSON obyekt bo'lishi kerak.")
    old = section.read()
    new = merge_patch(old, patch)
    if new == old:
        raise ValidationError("Bu taklif hech narsani o'zgartirmaydi.")
    errors = section.validate(new)
    if errors:
        raise ValidationError(errors)
    return old, new


@transaction.atomic
def propose(section_key: str, patch: dict, summary: str = "") -> ConfigChange:
    ctx = current()
    check_role(ctx.actor, Role.ADMIN)
    section = get_section(section_key)
    _validated(section, patch)
    change = ConfigChange.objects.create(section=section.key, patch=patch, summary=summary[:300], via=ctx.via)
    record("config.proposed", change, after={"section": section.key, "patch": patch})
    return change


def propose_new_state(section_key: str, data: dict, summary: str = "") -> ConfigChange:
    """Used by web forms, which send the full new state."""
    return propose(section_key, make_patch(get_section(section_key).read(), data), summary)


def review(change: ConfigChange) -> dict:
    section = get_section(change.section)
    old = section.read()
    new = merge_patch(old, change.patch)
    errors = section.validate(new)
    impact = section.dry_run(new) if section.dry_run and not errors else None
    return {"section": section, "rows": diff_rows(section, old, new), "errors": errors, "impact": impact,
            "fingerprint": fingerprint(old)}


def _lock(change_id):
    # the tenant row serialises configuration changes of one company
    Tenant.objects.select_for_update().get(pk=require_tenant().pk)
    change = ConfigChange.objects.select_for_update().get(pk=change_id)
    if change.status != ConfigChange.Status.DRAFT:
        raise ValidationError("Bu taklif bo'yicha qaror qabul qilingan.")
    return change


@transaction.atomic
def approve(change_id, seen_fingerprint: str) -> ConfigChange:
    ctx = current()
    check_role(ctx.actor, Role.ADMIN)
    if ctx.via != "web":
        raise ValidationError("Sozlamani faqat veb-sahifada tasdiqlash mumkin.")
    change = _lock(change_id)
    section = get_section(change.section)
    old, new = _validated(section, change.patch)
    if fingerprint(old) != seen_fingerprint:
        raise ValidationError("Sozlama shu orada o'zgargan. Farqni qaytadan ko'rib chiqing.")
    last = ConfigVersion.objects.filter(section=section.key).first()
    if last is None:  # keep the starting state, so the very first change can be rolled back
        last = ConfigVersion.objects.create(section=section.key, number=1, data=old)
    section.apply(new)
    ConfigVersion.objects.create(section=section.key, number=last.number + 1, data=section.read(), change=change)
    change.status = ConfigChange.Status.APPROVED
    change.decided_by, change.decided_at = ctx.actor, timezone.now()
    change.save()
    record("config.approved", change, after={"section": section.key, "patch": change.patch})
    return change


@transaction.atomic
def reject(change_id) -> ConfigChange:
    ctx = current()
    check_role(ctx.actor, Role.ADMIN)
    if ctx.via != "web":
        raise ValidationError("Sozlamani faqat veb-sahifada rad etish mumkin.")
    change = _lock(change_id)
    change.status = ConfigChange.Status.REJECTED
    change.decided_by, change.decided_at = ctx.actor, timezone.now()
    change.save()
    record("config.rejected", change)
    return change


def rollback(version: ConfigVersion) -> ConfigChange:
    """Creates a new version with the old content; history stays complete."""
    section = get_section(version.section)
    old = section.read()
    if old == version.data:
        raise ValidationError("Hozirgi holat shu versiya bilan bir xil.")
    with transaction.atomic():
        change = propose(section.key, make_patch(old, version.data), f"{version.number}-versiyaga qaytarish")
        return approve(change.pk, fingerprint(old))


@transaction.atomic
def save_company(form):
    check_role(current().actor, Role.ADMIN)
    tenant = require_tenant()
    fields = list(form.cleaned_data)
    before = {f: form.initial.get(f) for f in fields}
    form.save()
    for f in fields:
        setattr(tenant, f, form.cleaned_data[f])
    record("tenant.updated", tenant, before=before, after={f: form.cleaned_data[f] for f in fields})
