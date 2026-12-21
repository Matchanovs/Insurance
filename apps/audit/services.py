import json

from django.core.serializers.json import DjangoJSONEncoder

from apps.core.crypto import EncryptedTextField
from apps.tenants.context import current, require_tenant

from .models import AuditLog

HIDDEN = {"password", "token", "pinfl", "passport", "bot_token", "secret", "insured_pinfl"}


def _clean(data):
    if data is None:
        return None
    data = {k: ("•••" if k in HIDDEN and v and k != "password" else v) for k, v in data.items()}
    return json.loads(json.dumps(data, cls=DjangoJSONEncoder))


def snapshot(obj, fields=None) -> dict:
    """Field values for the audit log. Encrypted values are never written, only whether they are filled."""
    out = {}
    for f in obj._meta.concrete_fields:
        if fields is not None and f.name not in fields:
            continue
        if fields is None and f.name in ("id", "tenant", "created_at", "updated_at", "created_by", "password"):
            continue
        value = getattr(obj, f.attname)
        if isinstance(f, EncryptedTextField):
            value = "•••" if value else ""
        elif f.is_relation:
            value = str(value) if value else None
        elif hasattr(value, "name") and hasattr(value, "storage"):
            value = value.name
        out[f.name] = value
    return out


def diff(before: dict, after: dict):
    keys = [k for k in after if before.get(k) != after.get(k)]
    return {k: before.get(k) for k in keys}, {k: after[k] for k in keys}


def record(action: str, obj, before=None, after=None, claim=None) -> AuditLog | None:
    """Write one entry. With both `before` and `after` only the changed fields are kept."""
    ctx = current()
    if before is not None and after is not None:
        before, after = diff(before, after)
    claim_id = claim.pk if claim is not None else getattr(obj, "claim_id", None)
    if claim is None and obj._meta.model_name == "claim":
        claim_id = obj.pk
    label = getattr(obj, "audit_label", None) or str(obj)
    return AuditLog.objects.create(
        tenant=require_tenant(),
        actor=ctx.actor,
        via=ctx.via,
        ip=ctx.ip,
        action=action,
        object_type=obj._meta.model_name,
        object_id=str(obj.pk),
        object_label=label[:200],
        claim_id=claim_id,
        before=_clean(before),
        after=_clean(after),
    )
