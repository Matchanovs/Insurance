"""Who sees which claims. The web pages, file links and MCP all use this."""
from django.core.exceptions import PermissionDenied

from apps.accounts.models import Role

from .models import Claim, Status

AFTER_COMMITTEE = [Status.COMMITTEE_REVIEW, Status.APPROVED, Status.REJECTED, Status.PAID, Status.CLOSED]
FOR_FINANCE = [Status.APPROVED, Status.REJECTED, Status.PAID, Status.CLOSED]


def visible_claims(user):
    claims = Claim.objects.select_related("insured", "applicant", "assigned_to", "policy", "policy__beneficiary",
                                          "product")
    if user.has_role(Role.SPECIALIST):
        return claims
    allowed = set()
    if user.has_role(Role.SECRETARY, Role.COMMITTEE):
        allowed.update(AFTER_COMMITTEE)
    if user.has_role(Role.FINANCE):
        allowed.update(FOR_FINANCE)
    return claims.filter(status__in=allowed) if allowed else claims.none()


def works_on(user, claim) -> bool:
    """A specialist may change claims that are assigned to them or to nobody."""
    return user is not None and user.has_role(Role.SPECIALIST) and claim.assigned_to_id in (None, user.pk)


def check_works_on(user, claim):
    if not works_on(user, claim):
        raise PermissionDenied("Bu da'vo sizga biriktirilmagan. Avval uni o'zingizga oling.")
