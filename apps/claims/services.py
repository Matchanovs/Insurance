from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.accounts.permissions import check_role
from apps.audit.services import record, snapshot
from apps.configuration.schema import get_setting
from apps.core.text import has_cyrillic, to_cyrillic
from apps.core.workdays import add_working_days
from apps.events.services import emit
from apps.tenants.context import current
from apps.tenants.models import Counter

from .access import check_works_on, works_on
from .fields import BY_KEY, fields_for, to_python, to_text
from .models import Claim, ClaimFact, ClaimTransition, LoanDebt, Note, Party, PendingAction, Status

SYSTEM = "system"
# SPEC §3: (from, to) -> who may do it
TRANSITIONS = {
    (Status.DOCS_COLLECTING, Status.UNDER_REVIEW): (SYSTEM, Role.SPECIALIST),
    (Status.UNDER_REVIEW, Status.DOCS_COLLECTING): (Role.SPECIALIST,),
    (Status.UNDER_REVIEW, Status.COMMITTEE_REVIEW): (Role.SPECIALIST,),
    (Status.COMMITTEE_REVIEW, Status.UNDER_REVIEW): (Role.COMMITTEE, Role.SECRETARY),
    (Status.COMMITTEE_REVIEW, Status.APPROVED): (SYSTEM,),
    (Status.COMMITTEE_REVIEW, Status.REJECTED): (Role.COMMITTEE, Role.SECRETARY),
    (Status.APPROVED, Status.PAID): (Role.FINANCE,),
    (Status.PAID, Status.CLOSED): (SYSTEM, Role.FINANCE),
    (Status.REJECTED, Status.CLOSED): (SYSTEM, Role.FINANCE),
}
_conditions: dict[tuple, list] = {}


def condition(from_status, to_status):
    """Registers a check that must pass before a transition; it raises ValidationError with an Uzbek text."""

    def decorator(fn):
        _conditions.setdefault((from_status, to_status), []).append(fn)
        return fn

    return decorator


def lock(claim) -> Claim:
    """Fresh claim row, locked until the transaction ends. Every change starts with this."""
    return Claim.objects.select_for_update(of=("self",)).select_related("insured", "policy", "product").get(
        pk=getattr(claim, "pk", claim))


@transaction.atomic
def transition(claim, to_status, comment="", system=False) -> Claim:
    """The only way to change a claim's status. `system=True` is for rules that react to an event."""
    claim = lock(claim)
    step = (Status(claim.status), Status(to_status))
    allowed = TRANSITIONS.get(step)
    if allowed is None:
        raise ValidationError(f"«{step[0].label}» holatidan «{step[1].label}» holatiga o'tkazib bo'lmaydi.")
    actor = current().actor
    if not (system and SYSTEM in allowed):
        roles = [r for r in allowed if r != SYSTEM]
        if not roles:
            raise PermissionDenied("Bu holatga faqat tizim o'tkazadi.")
        check_role(actor, *roles)
        if roles == [Role.SPECIALIST]:
            check_works_on(actor, claim)
    for check in _conditions.get(step, []):
        check(claim, comment)
    now = timezone.now()
    before = {"status": claim.status, "round_no": claim.round_no}
    seconds = max(int((now - claim.status_since).total_seconds()), 0)
    claim.status, claim.status_since = to_status, now
    claim.sla_due_at = due_at(to_status, now)
    if step == (Status.COMMITTEE_REVIEW, Status.UNDER_REVIEW):
        claim.round_no += 1
    claim.save()
    ClaimTransition.objects.create(claim=claim, from_status=step[0], to_status=to_status, comment=comment,
                                   seconds_in_previous=seconds)
    after = {"status": to_status, "round_no": claim.round_no}
    if comment:
        after["comment"] = comment
    record("claim.status", claim, before=before, after=after)
    emit("claim.status_changed", claim=str(claim.pk), code=claim.code, from_status=step[0], to_status=to_status)
    return claim


def due_at(status, start):
    if status == Status.UNDER_REVIEW:
        return add_working_days(start, get_setting("sla_under_review_days"))
    if status == Status.COMMITTEE_REVIEW:
        return add_working_days(start, get_setting("sla_committee_days"))
    return None


POLICY_FIELDS = ["policy_number", "contract_number", "contract_date", "period_start", "period_end",
                 "insured_full_name", "insured_birth_date", "sum_insured", "premium", "premium_paid_date",
                 "loan_contract_number"]


@transaction.atomic
def create_claim(policy, claim_type, applicant_name="", applicant_phone="", applicant_relation="", assign_to=None):
    actor = current().actor
    check_role(actor, Role.SPECIALIST)
    now = timezone.now()
    year = timezone.localdate().year
    code = f"K-{year}-{Counter.next(f'claim:{year}'):04d}"
    insured = Party.objects.create(full_name=policy.insured_full_name, birth_date=policy.insured_birth_date,
                                   pinfl=policy.insured_pinfl)
    applicant = None
    if applicant_name or applicant_phone:
        applicant = Party.objects.create(full_name=applicant_name or "Ariza beruvchi", phones=applicant_phone)
    saved = {f: to_text(getattr(policy, f)) for f in POLICY_FIELDS}
    saved["beneficiary"] = policy.beneficiary.name if policy.beneficiary else ""
    claim = Claim.objects.create(
        code=code, product=policy.product, claim_type=claim_type, policy=policy, policy_snapshot=saved,
        insured=insured, applicant=applicant, applicant_relation=applicant_relation, status_since=now,
        assigned_to=assign_to or actor,
    )
    ClaimTransition.objects.create(claim=claim, to_status=Status.DOCS_COLLECTING)
    record("claim.created", claim, after={"code": code, "policy": policy.policy_number, "claim_type": claim_type})
    _prefill_from_policy(claim)
    if applicant_name:
        suggest_fact(claim, "applicant_full_name", cyrillic(applicant_name), "da'vo ochilganda kiritilgan")
    if applicant_relation:
        suggest_fact(claim, "applicant_relation", cyrillic(applicant_relation), "da'vo ochilganda kiritilgan")
    emit("claim.created", claim=str(claim.pk), code=code)
    return claim


def cyrillic(text):
    return text if has_cyrillic(text) else to_cyrillic(text)


def _prefill_from_policy(claim):
    p = claim.policy
    for key in ("insured_birth_date", "contract_number", "contract_date", "policy_number", "period_start",
                "period_end", "sum_insured", "premium", "premium_paid_date"):
        suggest_fact(claim, key, to_text(getattr(p, key)), "polis reyestri")
    for key, value in (("insured_full_name", p.insured_full_name),
                       ("beneficiary_name", p.beneficiary.name if p.beneficiary else "")):
        source = "polis reyestri" if has_cyrillic(value) else "polis reyestri, kirillchaga o'girildi"
        suggest_fact(claim, key, cyrillic(value), source)


def suggest_fact(claim, key, value, source, document=None):
    """Fill a field from a document or the registry. Never overwrites what a person entered or confirmed."""
    if not value or key not in BY_KEY or claim.claim_type not in BY_KEY[key].types:
        return
    fact, _ = ClaimFact.objects.get_or_create(claim=claim, field=key)
    if fact.confirmed_by_id or fact.source == "qo'lda kiritilgan":
        return
    fact.value, fact.source, fact.source_document = to_text(value), source[:100], document
    fact.save()


def facts_of(claim) -> dict:
    """{field: typed value or None} for all fields of this claim type."""
    stored = {f.field: f.value for f in ClaimFact.objects.filter(claim=claim)}
    return {f.key: to_python(f, stored.get(f.key, "")) for f in fields_for(claim.claim_type)}


@transaction.atomic
def save_facts(claim, values: dict, confirmed: set) -> Claim:
    """values: {field: typed value}. A changed value must be confirmed again in the same save."""
    claim = editable(claim)
    actor = current().actor
    existing = {f.field: f for f in ClaimFact.objects.filter(claim=claim)}
    before, after = {}, {}
    now = timezone.now()
    for key, value in values.items():
        if key not in BY_KEY or claim.claim_type not in BY_KEY[key].types:
            continue
        fact = existing.get(key) or ClaimFact(claim=claim, field=key)
        text = to_text(value)
        changed = fact.value != text
        if changed:
            before[key], after[key] = fact.value, text
            fact.value, fact.source, fact.source_document = text, "qo'lda kiritilgan", None
            fact.confirmed_by = fact.confirmed_at = None
        want = key in confirmed and bool(text)
        if want != bool(fact.confirmed_by_id):
            fact.confirmed_by, fact.confirmed_at = (actor, now) if want else (None, None)
            after[f"{key}:tasdiq"], before[f"{key}:tasdiq"] = want, not want
            changed = True
        if changed:
            fact.save()
    if after:
        record("claim.facts", claim, before=before, after=after)
    _sync_parties(claim)
    return claim


def _sync_parties(claim):
    facts = facts_of(claim)
    if facts.get("applicant_full_name"):
        if claim.applicant is None:
            claim.applicant = Party.objects.create(full_name=facts["applicant_full_name"])
        elif claim.applicant.full_name == "Ariza beruvchi":
            claim.applicant.full_name = facts["applicant_full_name"]
            claim.applicant.save()
    claim.protocol_date = facts.get("protocol_date")
    claim.payout_amount = payout(claim)["amount"]
    claim.save()


def editable(claim) -> Claim:
    claim = lock(claim)
    check_works_on(current().actor, claim)
    if not claim.editable:
        raise ValidationError("Da'vo qo'mitaga yuborilgan, ma'lumotlarni o'zgartirib bo'lmaydi.")
    return claim


def payout(claim) -> dict:
    """OPEN-2: the bank's stated total counts. OPEN-1: never more than the sum insured."""
    loans = list(LoanDebt.objects.filter(claim=claim))
    debt = sum((x.total_stated for x in loans), Decimal(0))
    fact = ClaimFact.objects.filter(claim=claim, field="sum_insured").first()
    cap = to_python(BY_KEY["sum_insured"], fact.value) if fact else None
    amount = None
    if loans and cap is not None:
        amount = min(debt, cap)
    return {"debt": debt, "sum_insured": cap, "amount": amount, "capped": amount is not None and debt > cap}


@transaction.atomic
def save_loan(claim, loan: LoanDebt) -> LoanDebt:
    claim = editable(claim)
    adding = loan._state.adding
    before = None if adding else snapshot(LoanDebt.objects.get(pk=loan.pk, claim=claim))
    loan.claim, loan.confirmed = claim, True
    if adding:
        loan.order = LoanDebt.objects.filter(claim=claim).count()
    loan.save()
    record("loan.created" if adding else "loan.updated", loan, before=before, after=snapshot(loan), claim=claim)
    claim.payout_amount = payout(claim)["amount"]
    claim.save()
    return loan


@transaction.atomic
def delete_loan(claim, loan_id):
    claim = editable(claim)
    loan = LoanDebt.objects.get(pk=loan_id, claim=claim)
    record("loan.deleted", loan, after=snapshot(loan), claim=claim)
    loan.delete()
    claim.payout_amount = payout(claim)["amount"]
    claim.save()


@transaction.atomic
def add_note(claim, text, kind=Note.Kind.INTERNAL) -> Note:
    actor = current().actor
    check_role(actor, Role.SPECIALIST, Role.SECRETARY)
    text = (text or "").strip()
    if not text:
        raise ValidationError("Izoh matni bo'sh.")
    if len(text) > 4000:
        raise ValidationError("Izoh juda uzun (4000 belgidan oshmasin).")
    note = Note.objects.create(claim=claim, text=text, kind=kind)
    record("note.created", note, after={"kind": kind, "text": text}, claim=claim)
    return note


@transaction.atomic
def assign(claim, user: User) -> Claim:
    actor = current().actor
    check_role(actor, Role.SPECIALIST)
    if not user.has_role(Role.SPECIALIST):
        raise ValidationError("Da'vo faqat mutaxassisga biriktiriladi.")
    claim = lock(claim)
    before = {"assigned_to": claim.assigned_to.full_name if claim.assigned_to else None}
    claim.assigned_to = user
    claim.save()
    record("claim.assigned", claim, before=before, after={"assigned_to": user.full_name})
    if user != actor:
        emit("claim.assigned", claim=str(claim.pk), code=claim.code, user=str(user.pk))
    return claim


@transaction.atomic
def save_applicant(claim, party: Party, relation: str) -> Claim:
    claim = editable(claim)
    before = snapshot(Party.objects.get(pk=party.pk)) if not party._state.adding else None
    party.save()
    claim.applicant, claim.applicant_relation = party, relation
    claim.save()
    record("claim.applicant", party, before=before, after=snapshot(party), claim=claim)
    suggest_fact(claim, "applicant_full_name", cyrillic(party.full_name), "ariza beruvchi ma'lumoti")
    suggest_fact(claim, "applicant_relation", cyrillic(relation), "ariza beruvchi ma'lumoti")
    return claim


@transaction.atomic
def propose_reminder(claim, text: str) -> PendingAction:
    actor = current().actor
    check_works_on(actor, claim)
    text = (text or "").strip()
    if not 1 <= len(text) <= 3000:
        raise ValidationError("Matn 1 dan 3000 belgigacha bo'lishi kerak.")
    action = PendingAction.objects.create(claim=claim, kind="send_reminder", payload={"text": text})
    record("ai.reminder_proposed", action, after={"text": text}, claim=claim)
    return action


@transaction.atomic
def decide_action(action_id, confirm: bool) -> PendingAction:
    from apps.telegram_bot.services import send_reminder

    ctx = current()
    if ctx.via != "web":
        raise PermissionDenied("AI taklifini faqat veb-sahifada tasdiqlash mumkin.")
    action = PendingAction.objects.select_for_update(of=("self",)).select_related("claim").get(pk=action_id)
    if not works_on(ctx.actor, action.claim):
        raise PermissionDenied("Bu da'vo sizga biriktirilmagan.")
    if action.status != PendingAction.Status.WAITING:
        raise ValidationError("Bu taklif bo'yicha qaror qabul qilingan.")
    if confirm:
        send_reminder(action.claim, action.payload["text"])
    action.status = PendingAction.Status.CONFIRMED if confirm else PendingAction.Status.DECLINED
    action.decided_by, action.decided_at = ctx.actor, timezone.now()
    action.save()
    record("ai.reminder_confirmed" if confirm else "ai.reminder_declined", action, claim=action.claim)
    return action


def reminder_due(claim, now=None) -> bool:
    now = now or timezone.now()
    since = claim.last_reminder_at or claim.created_at
    return now - since >= timedelta(days=get_setting("reminder_days"))
