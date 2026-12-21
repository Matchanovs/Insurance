from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Avg, Count, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from apps.accounts.models import Role
from apps.accounts.permissions import check_role
from apps.audit.services import record
from apps.claims import services as claims
from apps.claims.models import Claim, ClaimTransition, Status
from apps.core.parsing import format_money
from apps.tenants.context import current

from .models import Payment


def _web_only():
    if current().via != "web":
        raise PermissionDenied("To'lovni faqat veb-sahifada kiritish mumkin.")


@transaction.atomic
def register_payment(claim, amount, paid_at, payment_order_no, comment="") -> Payment:
    check_role(current().actor, Role.FINANCE)
    _web_only()
    claim = claims.lock(claim)
    if claim.status != Status.APPROVED:
        raise ValidationError("To'lov faqat tasdiqlangan da'vo uchun kiritiladi.")
    if amount <= 0:
        raise ValidationError("Summa noldan katta bo'lishi kerak.")
    if amount != claim.payout_amount and not comment.strip():
        raise ValidationError(f"Summa qo'mita tasdiqlagan summadan ({format_money(claim.payout_amount)}) farq qiladi. "
                              "Sababini izohda yozing.")
    if paid_at > timezone.localdate():
        raise ValidationError("To'lov sanasi kelajakda bo'lishi mumkin emas.")
    if paid_at < timezone.localtime(claim.status_since).date():
        raise ValidationError("To'lov sanasi qo'mita qaroridan oldin bo'lishi mumkin emas.")
    payment = Payment.objects.create(claim=claim, amount=amount, paid_at=paid_at, bank=claim.policy.beneficiary,
                                     payment_order_no=payment_order_no.strip(), comment=comment.strip())
    record("payment.registered", payment, claim=claim, after={
        "amount": amount, "paid_at": paid_at, "payment_order_no": payment_order_no, "comment": comment})
    claims.transition(claim, Status.PAID)
    return payment


@transaction.atomic
def close(claim) -> Claim:
    check_role(current().actor, Role.FINANCE)
    _web_only()
    return claims.transition(claim, Status.CLOSED)


def statistics() -> dict:
    """Numbers only, no personal data: every role may see them."""
    counts = dict(Claim.objects.values_list("status").annotate(n=Count("id")).order_by())
    stages = {r["from_status"]: r["avg"] for r in ClaimTransition.objects.exclude(from_status="").exclude(
        from_status__in=[Status.REJECTED, Status.PAID]).values("from_status").annotate(
        avg=Avg("seconds_in_previous")).order_by()}
    since = (timezone.localdate().replace(day=1) - timedelta(days=330)).replace(day=1)
    opened = {r["m"].strftime("%Y-%m"): r["n"] for r in Claim.objects.filter(created_at__date__gte=since).annotate(
        m=TruncMonth("created_at")).values("m").annotate(n=Count("id")).order_by()}
    paid = {r["m"].strftime("%Y-%m"): r for r in Payment.objects.filter(paid_at__gte=since).annotate(
        m=TruncMonth("paid_at")).values("m").annotate(n=Count("id"), total=Sum("amount")).order_by()}
    months = [{"month": f"{m[5:]}.{m[:4]}", "opened": opened.get(m, 0), "paid": paid.get(m, {}).get("n", 0),
               "total": paid.get(m, {}).get("total") or 0} for m in sorted(set(opened) | set(paid), reverse=True)]
    return {
        "statuses": [(s, s.label, counts.get(s.value, 0)) for s in Status],
        "open": sum(n for s, n in counts.items() if s != Status.CLOSED),
        "overdue": Claim.objects.filter(sla_due_at__lt=timezone.now()).count(),
        "stages": [(s.label, float(stages[s.value]) / 86400) for s in Status if stages.get(s.value) is not None],
        "months": months,
    }
