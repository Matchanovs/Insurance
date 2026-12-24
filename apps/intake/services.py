import logging

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import Role
from apps.accounts.permissions import check_role
from apps.audit.services import record
from apps.claims import services as claims
from apps.claims.models import Claim
from apps.core.parsing import parse_date
from apps.core.text import name_key
from apps.documents import services as documents
from apps.documents.models import Document
from apps.events.services import emit
from apps.policies.services import match_policy
from apps.tenants.context import current, tenant_context

from . import mail
from .models import IntakeItem, Mailbox

log = logging.getLogger(__name__)


def poll(box: Mailbox) -> int:
    """Save new messages of one mailbox. Must run in the mailbox's tenant."""
    count, error = 0, ""
    try:
        for uid, raw in mail.fetch_new(box):
            if raw:
                try:
                    count += receive(raw, box) is not None
                except Exception as exc:  # one broken message must not block the mailbox
                    log.error("mailbox %s: message %s failed: %s", box.pk, uid, type(exc).__name__)
                    _receive_broken(raw, box)
            box.last_uid = uid
            Mailbox.objects.filter(pk=box.pk).update(last_uid=uid, uid_validity=box.uid_validity)
    except mail.MailboxError as exc:
        error = str(exc)
    Mailbox.objects.filter(pk=box.pk).update(last_polled_at=timezone.now(), last_error=error[:300],
                                             uid_validity=box.uid_validity)
    return count


def receive(raw: bytes, box: Mailbox | None = None) -> IntakeItem | None:
    """One message -> inbox item with documents. None when the message was already received."""
    data = mail.parse(raw)
    with tenant_context(current().tenant, None, "email"):
        if IntakeItem.objects.filter(message_id=data["message_id"]).exists():
            return None
        try:
            with transaction.atomic():
                item = IntakeItem(
                    mailbox=box, sender=data["sender"], subject=data["subject"], body=data["body"],
                    received_at=data["received_at"], message_id=data["message_id"])
                item.raw.save(f"{item.pk}.eml", ContentFile(raw), save=False)
                item.save()
        except IntegrityError:  # two pollers at the same moment
            return None
        doc_type = "bank_notice" if box and box.purpose == Mailbox.Purpose.BANK else ""
        for name, content in data["attachments"]:
            try:
                documents.store(content, name, intake_item=item, doc_type=doc_type, channel="email")
            except ValidationError as exc:
                item.problems.append(f"{name}: {' '.join(exc.messages)}")
        item.save()
        record("intake.received", item, after={"sender": item.sender, "attachments": len(data["attachments"])})
        for code in data["codes"]:
            claim = Claim.objects.filter(code=code).first()
            if claim and claim.editable:
                _attach(item, claim)
                break
        else:
            if box and box.purpose == Mailbox.Purpose.BANK:
                emit("intake.received", item=str(item.pk))
    return item


@transaction.atomic
def _receive_broken(raw, box):
    """Keep a trace of a message we could not process, so nobody misses it."""
    import hashlib

    key = f"sha256:{hashlib.sha256(raw).hexdigest()}"
    if IntakeItem.objects.filter(message_id=key).exists():
        return
    item = IntakeItem(mailbox=box, subject="(xatni o'qib bo'lmadi)", received_at=timezone.now(), message_id=key,
                      problems=["Xat buzilgan. Uni pochta qutisining o'zida oching."])
    item.raw.save(f"{item.pk}.eml", ContentFile(raw), save=False)
    item.save()


def _attach(item, claim):
    """Files that arrive with a claim code in the subject; a specialist still reviews each one."""
    with transaction.atomic():
        claim = claims.lock(claim)
        for d in Document.objects.filter(intake_item=item, claim=None):
            if not Document.objects.filter(claim=claim, sha256=d.sha256).exists():
                d.claim = claim
                if d.doc_type == "bank_notice" and item.mailbox and item.mailbox.purpose != Mailbox.Purpose.BANK:
                    d.doc_type = ""
                d.save()
        item.status, item.linked_claim = IntakeItem.Status.LINKED, claim
        item.save()
        record("intake.linked", item, after={"claim": claim.code, "auto": True}, claim=claim)
        emit("claim.documents_received", claim=str(claim.pk), code=claim.code)


def borrowers(item) -> list[dict]:
    """People found in the item's documents, each with the matching policy if there is exactly one."""
    out, seen = [], set()
    for d in item.documents.all():
        for b in (d.extracted or {}).get("borrowers", []):
            key = (b.get("loan_contract_number"), name_key(b.get("full_name", "")))
            if key in seen:
                continue
            seen.add(key)
            birth = parse_date(b["birth_date"]) if b.get("birth_date") else None
            policy, how = match_policy(b.get("loan_contract_number", ""), b.get("full_name", ""), birth)
            out.append({**b, "policy": policy, "how": how, "document": d,
                        "claim": Claim.objects.filter(policy=policy).first() if policy else None})
    return out


def refresh_match(item):
    """After text recognition: remember the policy for the inbox list."""
    found = [b for b in borrowers(item) if b["policy"]]
    policy, how = (found[0]["policy"], found[0]["how"]) if found else (None, "")
    if len(found) > 1:
        how = f"{len(found)} ta qarz oluvchi topildi"
    IntakeItem.objects.filter(pk=item.pk).update(matched_policy=policy, match_note=how)


@transaction.atomic
def open_claim(item, policy, claim_type, **applicant) -> Claim:
    check_role(current().actor, Role.SPECIALIST)
    item = IntakeItem.objects.select_for_update().get(pk=item.pk)
    claim = claims.create_claim(policy, claim_type, **applicant)
    _link(item, claim)
    return claim


@transaction.atomic
def link(item, claim) -> IntakeItem:
    claims.check_works_on(current().actor, claim)
    item = IntakeItem.objects.select_for_update().get(pk=item.pk)
    claim = claims.lock(claim)
    if not claim.editable:
        raise ValidationError("Bu da'voga endi hujjat biriktirib bo'lmaydi.")
    _link(item, claim)
    return item


def _link(item, claim):
    for d in Document.objects.filter(intake_item=item).order_by("created_at"):
        if d.claim_id != claim.pk:
            documents.link(d, claim)
    item.status, item.linked_claim = IntakeItem.Status.LINKED, claim
    item.save()
    record("intake.linked", item, after={"claim": claim.code}, claim=claim)


@transaction.atomic
def ignore(item):
    check_role(current().actor, Role.SPECIALIST)
    item = IntakeItem.objects.select_for_update().get(pk=item.pk)
    if item.status == IntakeItem.Status.LINKED:
        raise ValidationError("Xat da'voga biriktirilgan.")
    item.status = IntakeItem.Status.IGNORED if item.status == IntakeItem.Status.NEW else IntakeItem.Status.NEW
    item.save()
    record("intake.ignored" if item.status == IntakeItem.Status.IGNORED else "intake.restored", item)
    return item
