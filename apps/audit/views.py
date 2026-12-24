from django.core.paginator import Paginator
from django.shortcuts import render

from apps.accounts.models import Role, User
from apps.accounts.permissions import role_required
from apps.core.parsing import ParseError, parse_date

from .labels import LABELS
from .models import AuditLog


@role_required(Role.ADMIN)
def audit_list(request):
    entries = AuditLog.objects.select_related("actor")
    g = request.GET
    if g.get("action"):
        entries = entries.filter(action=g["action"])
    if g.get("via"):
        entries = entries.filter(via=g["via"])
    if g.get("actor"):
        actor = User.in_tenant().filter(username=g["actor"]).first()
        entries = entries.filter(actor=actor)
    for key, lookup in (("from", "at__date__gte"), ("to", "at__date__lte")):
        try:
            if g.get(key):
                entries = entries.filter(**{lookup: parse_date(g[key])})
        except ParseError:
            pass
    page = Paginator(entries, 50).get_page(g.get("page"))
    # an administrator without a claims role sees that something happened to a claim, but not the personal data
    may_see_claims = request.user.has_role(Role.SPECIALIST, Role.SECRETARY)
    for entry in page:
        entry.hidden = entry.claim_id is not None and not may_see_claims
        if entry.object_type == "policy" and not may_see_claims:
            entry.hidden = True
    return render(request, "audit/list.html", {
        "page": page, "labels": sorted(LABELS.items(), key=lambda x: x[1]), "users": User.in_tenant(),
        "vias": ["web", "mcp", "telegram", "email", "system"],
    })
