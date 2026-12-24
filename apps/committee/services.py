from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role
from apps.audit.services import record
from apps.claims import services as claims
from apps.claims.models import Status
from apps.configuration.schema import get_setting
from apps.protocols import services as protocols
from apps.tenants.context import current
from apps.tenants.models import Counter

from .models import CommitteeConfig, CommitteeRole, CommitteeRound, CommitteeVote

Vote = CommitteeVote.Vote
REJECT_REASONS = [
    ("not_insured_event", "Hodisa sug'urta hodisasi emas"),
    ("exclusion", "Qoidalardagi istisno qo'llanadi"),
    ("out_of_period", "Hodisa sug'urta davridan tashqarida"),
    ("false_documents", "Hujjatlar ishonchli emas"),
    ("other", "Boshqa sabab"),
]


def config_for(product) -> CommitteeConfig | None:
    return CommitteeConfig.objects.filter(product=product).first()


def _members(product):
    config = config_for(product)
    rows = list(config.members.select_related("user")) if config else []
    problems = [str(m.user) for m in rows if m.required and not m.user.has_role(Role.COMMITTEE, Role.SECRETARY)]
    if problems:
        raise ValidationError(f"Qo'mita a'zosi faol emas yoki unga «Qo'mita a'zosi» roli berilmagan: "
                              f"{', '.join(problems)}.")
    if not any(m.required for m in rows):
        raise ValidationError("Sug'urta qo'mitasi sozlanmagan. Administrator a'zolarni kiritishi kerak.")
    return [{"user": str(m.user_id), "name": m.user.full_name, "role": m.role, "required": m.required}
            for m in rows if m.user.has_role(Role.COMMITTEE, Role.SECRETARY)]


@transaction.atomic
def send(claim) -> CommitteeRound:
    claim = claims.lock(claim)
    claims.check_works_on(current().actor, claim)
    members = _members(claim.product)
    claim = claims.transition(claim, Status.COMMITTEE_REVIEW)  # runs the checks
    round_ = CommitteeRound.objects.create(claim=claim, round_no=claim.round_no, members=members,
                                           document=protocols.current_document(claim))
    record("committee.sent", claim, after={"round": claim.round_no, "members": [m["name"] for m in members]})
    return round_


def current_round(claim):
    return CommitteeRound.objects.filter(claim=claim, round_no=claim.round_no).first()


def member_of(round_, user):
    return next((m for m in round_.members if m["user"] == str(user.pk)), None) if round_ else None


@transaction.atomic
def vote(claim, choice, comment="", reason_code="") -> CommitteeVote:
    ctx = current()
    if ctx.via != "web":
        raise PermissionDenied("Ovoz faqat veb-sahifada beriladi.")
    claim = claims.lock(claim)
    if claim.status != Status.COMMITTEE_REVIEW:
        raise ValidationError("Da'vo hozir qo'mitada emas.")
    round_ = CommitteeRound.objects.select_for_update().get(claim=claim, round_no=claim.round_no)
    member = member_of(round_, ctx.actor)
    if member is None or not ctx.actor.has_role(Role.COMMITTEE, Role.SECRETARY):
        raise PermissionDenied("Siz bu da'vo bo'yicha qo'mita a'zosi emassiz.")
    comment = (comment or "").strip()
    choice = Vote(choice)
    if choice == Vote.RETURN and not comment:
        raise ValidationError("Qaytarish sababini yozing.")
    if choice == Vote.REJECT:
        if member["role"] != CommitteeRole.CHAIR:
            raise PermissionDenied("Da'voni faqat qo'mita raisi rad etishi mumkin.")
        reasons = dict(REJECT_REASONS)
        if reason_code not in reasons or not comment:
            raise ValidationError("Rad etish sababini tanlang va izoh yozing.")
    old = CommitteeVote.objects.filter(round=round_, member=ctx.actor).first()
    if old and old.vote == choice:
        raise ValidationError("Siz allaqachon ovoz bergansiz.")
    row = old or CommitteeVote(round=round_, claim=claim, member=ctx.actor)
    before = {"vote": old.vote} if old else None
    row.vote, row.comment = choice, comment
    row.save()
    record("committee.vote", row, before=before,
           after={"vote": choice, "round": round_.round_no, "comment": comment}, claim=claim)
    if choice == Vote.RETURN:
        _finish(round_, "returned")
        claims.transition(claim, Status.UNDER_REVIEW, comment=comment)
    elif choice == Vote.REJECT:
        _finish(round_, "rejected")
        claim.rejection_reason = f"{dict(REJECT_REASONS)[reason_code]}. {comment}"
        claim.save()
        claims.transition(claim, Status.REJECTED, comment=claim.rejection_reason)
        protocols.make_rejection(claims.lock(claim))
    elif not waiting_for(round_):
        _approve(claim, round_)
    return row


def waiting_for(round_) -> list[dict]:
    """Required members who have not approved yet."""
    approved = {str(pk) for pk in CommitteeVote.objects.filter(round=round_, vote=Vote.APPROVE).values_list(
        "member_id", flat=True)}
    return [m for m in round_.members if m["required"] and m["user"] not in approved]


def _finish(round_, outcome):
    round_.outcome, round_.finished_at = outcome, timezone.now()
    round_.save()


def _approve(claim, round_):
    number = get_setting("protocol_number_format").replace(
        "{seq}", str(Counter.next("protocol", start=get_setting("protocol_start_number"))))
    protocols.freeze(claim, round_.document, number)
    claim.protocol_number = number
    claim.protocol_date = claim.protocol_date or timezone.localdate()
    claim.payout_amount = claims.payout(claim)["amount"]
    claim.save()
    _finish(round_, "approved")
    claims.transition(claim, Status.APPROVED, system=True)
