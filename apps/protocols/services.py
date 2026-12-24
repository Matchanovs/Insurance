import copy
import hashlib
import json

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction

from apps.accounts.models import Role
from apps.accounts.permissions import check_role
from apps.audit.services import record
from apps.claims import services as claims
from apps.claims.models import ClaimFact, LoanDebt, Status
from apps.configuration.schema import get_setting
from apps.events.services import emit
from apps.tenants.context import current

from . import docx
from .context import CONFIGURED, SAMPLE, build_context
from .models import ProtocolDocument, ProtocolTemplate

Kind = ProtocolDocument.Kind
BLANK = "_____"


def draft_number() -> str:
    """Stands in the draft until the committee has approved it."""
    return get_setting("protocol_number_format").replace("{seq}", BLANK)


def facts_hash(claim) -> str:
    facts = sorted(ClaimFact.objects.filter(claim=claim).exclude(value="").values_list("field", "value"))
    loans = [[x.loan_contract_number, str(x.loan_amount), str(x.principal_balance), str(x.interest),
              str(x.total_stated)] for x in LoanDebt.objects.filter(claim=claim)]
    return hashlib.sha256(json.dumps([facts, loans]).encode()).hexdigest()


def current_document(claim) -> ProtocolDocument | None:
    """What the committee sees: the newest draft or hand-corrected file of this round (or an earlier one)."""
    return ProtocolDocument.objects.filter(claim=claim, kind__in=[Kind.DRAFT, Kind.UPLOADED]).first()


def is_fresh(document, claim) -> bool:
    return document.facts_hash == facts_hash(claim) and document.round_no == claim.round_no


def active_template(claim, decision=ProtocolTemplate.Decision.APPROVE):
    return ProtocolTemplate.objects.filter(product=claim.product_id, claim_type=claim.claim_type, decision=decision,
                                           is_active=True).first()


def _save(claim, kind, data, template=None, fingerprint=None) -> ProtocolDocument:
    document = ProtocolDocument(
        claim=claim, round_no=claim.round_no, kind=kind, template=template, sha256=hashlib.sha256(data).hexdigest(),
        facts_hash=fingerprint or facts_hash(claim), text=docx.to_text(data))
    document.file.save("protocol.docx", ContentFile(data), save=False)
    document.save()
    emit("protocol.created", document=str(document.pk))
    return document


def _read(field):
    with field.open("rb") as f:
        return f.read()


@transaction.atomic
def make_draft(claim) -> ProtocolDocument:
    claim = claims.editable(claim)
    if claim.status != Status.UNDER_REVIEW:
        raise ValidationError("Loyiha hujjatlar to'liq qabul qilingandan keyin tayyorlanadi.")
    template = active_template(claim)
    if template is None:
        raise ValidationError("Bu da'vo turi uchun bayonnoma shabloni yo'q. Administrator uni yuklashi kerak.")
    source, context = _read(template.file), build_context(claim, draft_number())
    used = docx.fields_used(source)
    empty = [label for key, label in CONFIGURED.items() if key in used and not context[key]]
    if empty:
        raise ValidationError("Bayonnomada bo'sh joy qoladi. Administrator Sozlamalarda to'ldirishi kerak: "
                              f"{', '.join(empty)}.")
    try:
        data = docx.render(source, context)
    except docx.TemplateProblem as exc:
        raise ValidationError(str(exc)) from exc
    document = _save(claim, Kind.DRAFT, data, template)
    record("protocol.draft", document, after={"round": claim.round_no, "template": str(template)}, claim=claim)
    return document


@transaction.atomic
def upload_final(claim, data: bytes) -> ProtocolDocument:
    """A draft that was corrected by hand in Word."""
    claim = claims.editable(claim)
    if claim.status != Status.UNDER_REVIEW:
        raise ValidationError("Faylni faqat ko'rib chiqish bosqichida yuklash mumkin.")
    if len(data) > 20 * 1024 * 1024:
        raise ValidationError("Fayl 20 MB dan katta.")
    try:
        docx.check_docx(data)
        text = docx.to_text(data)
    except docx.TemplateProblem as exc:
        raise ValidationError(str(exc)) from exc
    if draft_number() not in text:
        raise ValidationError(f"Hujjatda «{draft_number()}» yozuvi topilmadi. Uni o'chirmang: qo'mita "
                              "tasdiqlagandan keyin o'rniga bayonnoma raqami qo'yiladi.")
    document = _save(claim, Kind.UPLOADED, data)
    record("protocol.uploaded", document, after={"sha256": document.sha256}, claim=claim)
    return document


def freeze(claim, approved: ProtocolDocument, number: str) -> ProtocolDocument:
    """The exact file the committee approved, with the protocol number filled in. Runs inside the vote."""
    data, count = docx.replace(_read(approved.file), draft_number(), number)
    if count == 0:  # the number format was changed while the committee was voting
        data, count = docx.replace(_read(approved.file), BLANK, number)
        if count == 0:
            raise ValidationError("Bayonnomada raqam uchun joy topilmadi. Loyihani qayta tayyorlash kerak.")
    document = _save(claim, Kind.FROZEN, data, approved.template, approved.facts_hash)
    record("protocol.frozen", document, after={"number": number, "sha256": document.sha256}, claim=claim)
    return document


def make_rejection(claim) -> ProtocolDocument:
    """OPEN-4: the company's template when there is one, otherwise a simple decision record."""
    from .default_template import rejection_template

    template = active_template(claim, ProtocolTemplate.Decision.REJECT)
    source = _read(template.file) if template else rejection_template()
    try:
        data = docx.render(source, build_context(claim, ""))
    except docx.TemplateProblem as exc:
        raise ValidationError(str(exc)) from exc
    document = _save(claim, Kind.REJECTION, data, template)
    record("protocol.rejection", document, after={"sha256": document.sha256}, claim=claim)
    return document


def check_template(data: bytes):
    """A template that would fail for a real claim is refused on upload."""
    docx.check_docx(data)
    text = docx.to_text(docx.render(data, copy.deepcopy(SAMPLE)))
    if not text:
        raise docx.TemplateProblem("Shablon bo'sh.")
    if "{{" in text or "{%" in text:
        raise docx.TemplateProblem("Shablonda yopilmagan {{ }} yoki {% %} belgisi bor.")
    return text


@transaction.atomic
def add_template(product, claim_type, decision, data: bytes, note="", system=False) -> ProtocolTemplate:
    if not system:
        check_role(current().actor, Role.ADMIN)
    try:
        check_template(data)
    except docx.TemplateProblem as exc:
        raise ValidationError(str(exc)) from exc
    same = ProtocolTemplate.objects.select_for_update().filter(product=product, claim_type=claim_type,
                                                               decision=decision)
    versions = [t.version for t in same]
    same.update(is_active=False)
    template = ProtocolTemplate(product=product, claim_type=claim_type, decision=decision, note=note,
                                version=max(versions, default=0) + 1)
    template.file.save("template.docx", ContentFile(data), save=False)
    template.save()
    record("template.created", template, after={"version": template.version, "note": note})
    return template


@transaction.atomic
def activate_template(template_id):
    check_role(current().actor, Role.ADMIN)
    template = ProtocolTemplate.objects.get(pk=template_id)
    same = ProtocolTemplate.objects.select_for_update().filter(
        product=template.product_id, claim_type=template.claim_type, decision=template.decision)
    list(same)
    same.update(is_active=False)
    ProtocolTemplate.objects.filter(pk=template.pk).update(is_active=True)
    record("template.activated", template)
