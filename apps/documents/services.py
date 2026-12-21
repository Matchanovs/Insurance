import hashlib
import logging

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction

from apps.accounts.models import Role
from apps.accounts.permissions import check_role
from apps.audit.services import record
from apps.claims import services as claims
from apps.claims.models import LoanDebt, Status
from apps.core.parsing import parse_date, parse_decimal
from apps.core.text import name_key
from apps.events.services import emit
from apps.tenants.context import current

from .files import prepare
from .models import ChecklistItem, Document

log = logging.getLogger(__name__)


class Duplicate(ValidationError):
    """The same file is already in this claim."""


def checklist_items(claim):
    return list(ChecklistItem.objects.filter(template__product=claim.product_id,
                                             template__claim_type=claim.claim_type))


def checklist(claim) -> list[dict]:
    """[{item, status: accepted|pending|rejected|missing, documents}]"""
    by_type = {}
    for d in Document.objects.filter(claim=claim).defer("ocr_text"):
        by_type.setdefault(d.doc_type, []).append(d)
    rows = []
    for item in checklist_items(claim):
        docs = by_type.get(item.doc_type, [])
        states = {d.review_status for d in docs}
        status = next((s for s in ("accepted", "pending", "rejected") if s in states), "missing")
        rows.append({"item": item, "status": status, "documents": docs})
    return rows


def missing_items(claim, accepted_only=True):
    ok = {"accepted"} if accepted_only else {"accepted", "pending"}
    return [r["item"] for r in checklist(claim) if r["item"].required and r["status"] not in ok]


def is_complete(claim) -> bool:
    rows = checklist(claim)
    return any(r["item"].required for r in rows) and not missing_items(claim)


@transaction.atomic
def store(data: bytes, filename: str, *, claim=None, intake_item=None, doc_type="", channel="web") -> Document:
    """Check and save one file and queue text recognition. Permission is checked by the caller's channel."""
    content, mime, extension = prepare(data, filename)
    digest = hashlib.sha256(data).hexdigest()
    if claim is not None:
        claim = claims.lock(claim)
        if not claim.editable:
            raise ValidationError("Da'vo ko'rib chiqishga yuborilgan, hujjat qo'shib bo'lmaydi.")
        if doc_type and doc_type != "other" and doc_type not in {i.doc_type for i in checklist_items(claim)}:
            raise ValidationError("Bunday hujjat turi ro'yxatda yo'q.")
        if Document.objects.filter(claim=claim, sha256=digest).exists():
            raise Duplicate("Bu fayl allaqachon yuklangan.")
    document = Document(claim=claim, intake_item=intake_item, doc_type=doc_type, original_name=filename[-200:],
                        mime=mime, size=len(content), sha256=digest, channel=channel)
    document.file.save(f"x{extension}", ContentFile(content), save=False)
    document.save()
    record("document.uploaded", document, after={"doc_type": doc_type, "channel": channel, "sha256": digest},
           claim=claim)
    emit("document.uploaded", document=str(document.pk))
    return document


@transaction.atomic
def upload(claim, data, filename, doc_type="") -> Document:
    claims.check_works_on(current().actor, claim)
    return store(data, filename, claim=claim, doc_type=doc_type)


@transaction.atomic
def review(document_id, accept: bool, reason="", doc_type=None) -> Document:
    document = Document.objects.select_for_update().get(pk=document_id)
    if document.claim_id is None:
        raise ValidationError("Avval hujjatni da'voga biriktiring.")
    claim = claims.editable(document.claim)
    reason = reason.strip()
    if not accept and not reason:
        raise ValidationError("Rad etish sababini yozing.")
    types = {i.doc_type for i in checklist_items(claim)} | {"other"}
    if doc_type:
        if doc_type not in types:
            raise ValidationError("Bunday hujjat turi ro'yxatda yo'q.")
        document.doc_type = doc_type
    if accept and document.doc_type not in types:
        raise ValidationError("Avval hujjat turini tanlang.")
    before = {"review_status": document.review_status}
    document.review_status = Document.Review.ACCEPTED if accept else Document.Review.REJECTED
    document.rejection_reason = "" if accept else reason[:500]
    document.reviewed_by = current().actor
    document.save()
    record("document.accepted" if accept else "document.rejected", document, before=before,
           after={"review_status": document.review_status, "reason": reason, "doc_type": document.doc_type},
           claim=claim)
    if not accept:
        emit("document.rejected", document=str(document.pk), claim=str(claim.pk))
    apply_extraction(document)
    settle(claim)
    return document


def settle(claim):
    """Move the claim on when the checklist became complete, or back when it no longer is."""
    claim = claims.lock(claim)
    if claim.status == Status.DOCS_COLLECTING and is_complete(claim):
        claims.transition(claim, Status.UNDER_REVIEW, system=True)
    elif claim.status == Status.UNDER_REVIEW and not is_complete(claim):
        claims.transition(claim, Status.DOCS_COLLECTING, comment="Hujjatlar to'liq emas")


@transaction.atomic
def set_type(document_id, doc_type) -> Document:
    document = Document.objects.select_for_update().get(pk=document_id)
    claim = claims.editable(document.claim)
    if doc_type not in {i.doc_type for i in checklist_items(claim)} | {"other", ""}:
        raise ValidationError("Bunday hujjat turi ro'yxatda yo'q.")
    before = {"doc_type": document.doc_type}
    document.doc_type = doc_type
    document.save()
    record("document.typed", document, before=before, after={"doc_type": doc_type}, claim=claim)
    if document.ocr_status == Document.Ocr.DONE:
        from .extraction import extract

        document.extracted = extract(doc_type, document.ocr_text)
        document.save()
        apply_extraction(document)
    settle(claim)
    return document


@transaction.atomic
def link(document, claim, doc_type="") -> Document | None:
    """Attach a document from the inbox. A notice about several people is copied to each claim."""
    check_role(current().actor, Role.SPECIALIST)
    claim = claims.lock(claim)
    if Document.objects.filter(claim=claim, sha256=document.sha256).exists():
        return None
    if document.claim_id is not None:
        document = Document(**{f: getattr(document, f) for f in (
            "intake_item", "doc_type", "file", "original_name", "mime", "size", "sha256", "channel", "ocr_status",
            "ocr_text", "ocr_lang", "extracted")})
    document.claim = claim
    if doc_type and not document.doc_type:
        document.doc_type = doc_type
    document.save()
    record("document.linked", document, after={"claim": claim.code, "doc_type": document.doc_type}, claim=claim)
    if document.ocr_status == Document.Ocr.DONE:
        apply_extraction(document)
    elif document.ocr_status == Document.Ocr.WAITING:
        emit("document.uploaded", document=str(document.pk))
    return document


def borrower_for(claim, extracted):
    """The person in the bank notice who belongs to this claim."""
    borrowers = extracted.get("borrowers") or []
    number = claim.policy.loan_contract_number
    for b in borrowers:
        if number and b.get("loan_contract_number") == number:
            return b
    key = name_key(claim.insured.full_name)
    same = [b for b in borrowers if b.get("full_name") and name_key(b["full_name"]) == key]
    return same[0] if same else None


@transaction.atomic
def apply_extraction(document):
    """Offer recognised values to the claim as unconfirmed suggestions."""
    if document.claim_id is None or document.review_status == Document.Review.REJECTED:
        return
    claim = claims.lock(document.claim_id)
    data = document.extracted or {}
    if not claim.editable or not data:
        return
    if document.doc_type == "bank_notice":
        name = f"bank ma'lumotnomasi ({document.original_name})"
        claims.suggest_fact(claim, "bank_notice_date", data.get("notice_date"), name, document)
        claims.suggest_fact(claim, "notice_bank_name", data.get("bank_name"), name, document)
        key = name_key(claim.insured.full_name)
        for b in data.get("borrowers", []):
            mine = b is borrower_for(claim, data) or (b.get("full_name") and name_key(b["full_name"]) == key)
            number = b.get("loan_contract_number")
            if not (mine and number and b.get("principal") and b.get("total")):
                continue
            if LoanDebt.objects.filter(claim=claim, loan_contract_number=number).exists():
                continue
            principal, total = parse_decimal(b["principal"]), parse_decimal(b["total"])
            LoanDebt.objects.create(
                claim=claim, loan_contract_number=number[:80], principal_balance=principal, total_stated=total,
                interest=parse_decimal(b["interest"]) if b.get("interest") else total - principal,
                loan_amount=parse_decimal(b["loan_amount"]) if b.get("loan_amount") else 0,
                statement_date=parse_date(data["notice_date"]) if data.get("notice_date") else None,
                order=LoanDebt.objects.filter(claim=claim).count(), source_document=document, confirmed=False)
        claim.payout_amount = claims.payout(claim)["amount"]
        claim.save()
    for key, value in (data.get("facts") or {}).items():
        claims.suggest_fact(claim, key, value, f"OCR: {document.original_name}", document)
