from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import role_required
from apps.claims.models import Claim
from apps.documents.signing import file_url
from apps.policies.models import Policy
from apps.policies.services import search_policies

from . import mail, services
from .forms import OpenClaimForm
from .models import IntakeItem, Mailbox

specialist = role_required(Role.SPECIALIST)


@specialist
def inbox(request):
    status = request.GET.get("status", "new")
    items = IntakeItem.objects.select_related("linked_claim", "matched_policy").annotate(
        files=Count("documents")).order_by("-received_at")
    if status in IntakeItem.Status.values:
        items = items.filter(status=status)
    counts = dict(IntakeItem.objects.values_list("status").annotate(n=Count("id")).order_by())
    return render(request, "intake/list.html", {
        "page": Paginator(items, 50).get_page(request.GET.get("page")), "status": status,
        "tabs": [(s.value, s.label, counts.get(s.value, 0)) for s in IntakeItem.Status],
        "broken": Mailbox.objects.filter(is_active=True).exclude(last_error="")})


@specialist
def detail(request, pk):
    item = get_object_or_404(IntakeItem.objects.select_related("linked_claim"), pk=pk)
    documents = list(item.documents.all())
    for d in documents:
        d.url = file_url("document", d.pk, request.user)
    people = services.borrowers(item)
    q = request.GET.get("q", "").strip()
    found = search_policies(q)[:10] if q else []
    policy = Policy.objects.filter(pk=request.GET["policy"]).first() if _is_uuid(request.GET.get("policy")) else None
    form = OpenClaimForm(initial={"applicant_phone": ", ".join(people[0]["phones"]) if people else ""})
    return render(request, "intake/detail.html", {
        "item": item, "documents": documents, "people": people, "q": q, "found": found, "policy": policy,
        "form": form, "waiting": any(d.ocr_status == "waiting" for d in documents)})


def _is_uuid(text):
    import uuid

    try:
        return bool(uuid.UUID(text or ""))
    except ValueError:
        return False


@specialist
@require_POST
def open_claim(request, pk):
    item = get_object_or_404(IntakeItem, pk=pk)
    if not _is_uuid(request.POST.get("policy")):
        messages.error(request, "Avval polisni tanlang.")
        return redirect("intake:detail", pk=pk)
    policy = get_object_or_404(Policy.objects.select_related("product", "beneficiary"), pk=request.POST["policy"])
    form = OpenClaimForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Maydonlarni tekshiring.")
        return redirect("intake:detail", pk=pk)
    claim = services.open_claim(item, policy, **form.cleaned_data)
    messages.success(request, f"{claim.code} da'vosi ochildi.")
    return redirect("claims:detail", pk=claim.pk)


@specialist
@require_POST
def link(request, pk):
    item = get_object_or_404(IntakeItem, pk=pk)
    claim = Claim.objects.filter(code=request.POST.get("code", "").strip().upper()).first()
    if claim is None:
        messages.error(request, "Bunday kodli da'vo topilmadi.")
        return redirect("intake:detail", pk=pk)
    try:
        services.link(item, claim)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("intake:detail", pk=pk)
    messages.success(request, f"Xat {claim.code} da'vosiga biriktirildi.")
    return redirect("claims:detail", pk=claim.pk)


@specialist
@require_POST
def ignore(request, pk):
    try:
        services.ignore(get_object_or_404(IntakeItem, pk=pk))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("intake:list")


@role_required(Role.ADMIN)
@require_POST
def test_mailbox(request, pk):
    box = get_object_or_404(Mailbox, pk=pk)
    try:
        count = mail.test_connection(box)
        messages.success(request, f"Ulanish ishladi. «{box.folder}» papkasida {count} ta xat bor.")
        Mailbox.objects.filter(pk=pk).update(last_error="")
    except mail.MailboxError as exc:
        messages.error(request, str(exc))
    return redirect("configuration:mailboxes_edit", pk=pk)
