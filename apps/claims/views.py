from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.models import Role, User
from apps.accounts.permissions import role_required
from apps.audit.models import AuditLog
from apps.checks import services as checks
from apps.checks.models import CheckResult
from apps.committee import services as committee
from apps.core.text import search_key
from apps.documents.services import checklist
from apps.documents.signing import file_url
from apps.intake.forms import OpenClaimForm
from apps.policies.models import Policy
from apps.protocols.models import ProtocolDocument
from apps.protocols.services import current_document, is_fresh
from apps.telegram_bot.services import active_bot, existing_claim_link

from . import services
from .access import visible_claims, works_on
from .forms import ApplicantForm, AssignForm, FactsForm, LoanForm, NoteForm
from .models import ClaimFact, LoanDebt, Party, PendingAction, Status

staff = role_required(Role.SPECIALIST, Role.SECRETARY, Role.COMMITTEE, Role.FINANCE)
specialist = role_required(Role.SPECIALIST)
STEPS = [Status.DOCS_COLLECTING, Status.UNDER_REVIEW, Status.COMMITTEE_REVIEW, Status.APPROVED, Status.PAID,
         Status.CLOSED]


@staff
def claim_list(request):
    g = request.GET
    claims = visible_claims(request.user)
    if g.get("status") in Status.values:
        claims = claims.filter(status=g["status"])
    if g.get("assignee") == "me":
        claims = claims.filter(assigned_to=request.user)
    elif g.get("assignee"):
        claims = claims.filter(assigned_to__in=User.in_tenant().filter(username=g["assignee"]))
    if g.get("overdue"):
        claims = claims.filter(sla_due_at__lt=timezone.now())
    for word in search_key(g.get("q", "")).split():
        claims = claims.filter(Q(code__icontains=word) | Q(policy__search__contains=word)
                               | Q(protocol_number__icontains=word))
    specialists = User.in_tenant().filter(roles__contains=[Role.SPECIALIST])
    return render(request, "claims/list.html", {
        "page": Paginator(claims, 50).get_page(g.get("page")), "statuses": Status, "specialists": specialists})


def _tabs(user):
    tabs = [("documents", "Hujjatlar"), ("facts", "Ma'lumotlar"), ("checks", "Tekshiruvlar"),
            ("protocol", "Bayonnoma"), ("committee", "Qo'mita"), ("history", "Tarix")]
    if not user.has_role(Role.SPECIALIST, Role.SECRETARY):
        tabs = [t for t in tabs if t[0] != "history"]
    return tabs


@staff
def detail(request, pk):
    claim = get_object_or_404(visible_claims(request.user), pk=pk)
    tabs = _tabs(request.user)
    default = "documents" if claim.status == Status.DOCS_COLLECTING else "protocol" if request.user.has_role(
        Role.COMMITTEE, Role.FINANCE) and not request.user.has_role(Role.SPECIALIST) else "facts"
    tab = request.GET.get("tab")
    tab = tab if tab in dict(tabs) else default
    can_edit = works_on(request.user, claim) and claim.editable
    now = STEPS.index(claim.status) if claim.status in STEPS else 2
    ctx = {
        "claim": claim, "tabs": tabs, "tab": tab, "can_edit": can_edit, "mine": works_on(request.user, claim),
        "is_specialist": request.user.has_role(Role.SPECIALIST), "payout": services.payout(claim),
        "steps": [(s.label, "now" if i == now else "done" if i < now else "") for i, s in enumerate(STEPS)],
        "bot": active_bot(), "link": existing_claim_link(claim) if can_edit else None,
        "assign_form": AssignForm(initial={"user": claim.assigned_to_id}),
        "last_return": claim.transitions.filter(from_status=Status.COMMITTEE_REVIEW, to_status=Status.UNDER_REVIEW)
        .select_related("created_by").last() if claim.status == Status.UNDER_REVIEW else None,
    }
    globals()[f"_tab_{tab}"](request, claim, ctx)
    return render(request, "claims/detail.html", ctx)


def _tab_documents(request, claim, ctx):
    rows = checklist(claim)
    known = {r["item"].doc_type for r in rows}
    ctx["rows"] = rows
    ctx["others"] = [d for d in claim.documents.all() if d.doc_type not in known]
    documents = [d for r in rows for d in r["documents"]] + ctx["others"]
    for d in documents:
        d.url = file_url("document", d.pk, request.user)
    ctx["waiting"] = any(d.ocr_status == "waiting" for d in documents)


def _tab_facts(request, claim, ctx):
    facts = {f.field: f for f in ClaimFact.objects.filter(claim=claim).select_related("source_document",
                                                                                      "confirmed_by")}
    ctx["facts_form"] = FactsForm(claim=claim, facts=facts)
    ctx["loans"] = LoanDebt.objects.filter(claim=claim)
    ctx["loan_form"] = LoanForm()


def _tab_checks(request, claim, ctx):
    order = {"blocking": 0, "warning": 1, "info": 2}
    results = list(CheckResult.objects.filter(claim=claim).select_related("overridden_by"))
    ctx["results"] = sorted(results, key=lambda r: (r.passed, order[r.severity], r.title))
    rule = checks.config()["EXCLUSIONS_REVIEWED"]
    ticks = set(claim.exclusion_ticks.values_list("item", flat=True))
    ctx["exclusions"] = [(i, i in ticks) for i in rule["params"]["items"]] if rule["enabled"] else []


def _tab_protocol(request, claim, ctx):
    documents = list(ProtocolDocument.objects.filter(claim=claim).select_related("created_by"))
    for d in documents:
        d.url = file_url("protocol", d.pk, request.user, download=True)
        d.pdf_url = file_url("protocol-pdf", d.pk, request.user) if d.pdf else None
    latest = current_document(claim)
    ctx["documents"] = documents
    ctx["shown"] = documents[0] if documents else None
    ctx["fresh"] = latest is not None and is_fresh(latest, claim)
    ctx["ready"] = claim.status == Status.UNDER_REVIEW


def _tab_committee(request, claim, ctx):
    rounds = list(claim.rounds.prefetch_related("votes__member"))
    for r in rounds:
        votes = {str(v.member_id): v for v in r.votes.all()}
        r.rows = [{**m, "vote": votes.get(m["user"]), "label": dict(
            chair="Rais", deputy="Rais o'rinbosari", member="A'zo", secretary="Kotib", legal="Huquqshunos")[m["role"]]}
            for m in r.members]
    ctx["rounds"] = rounds
    active = committee.current_round(claim) if claim.status == Status.COMMITTEE_REVIEW else None
    ctx["me"] = committee.member_of(active, request.user)
    ctx["reasons"] = committee.REJECT_REASONS
    ctx["voted"] = active.votes.filter(member=request.user).first() if active else None


def _tab_history(request, claim, ctx):
    ctx["timeline"] = list(AuditLog.objects.filter(claim_id=claim.pk).exclude(action="checks.run").select_related(
        "actor")[:200])
    labels = dict(Status.choices)
    for entry in ctx["timeline"]:
        status = (entry.after or {}).get("status", "")
        entry.status_label = labels.get(status, status)
    ctx["notes"] = claim.notes.select_related("created_by")
    ctx["note_form"] = NoteForm()
    ctx["outgoing"] = claim.outgoing_messages.order_by("-created_at")[:20]


def _go(pk, tab):
    return redirect(reverse("claims:detail", args=[pk]) + f"?tab={tab}")


def _try(request, action, success):
    try:
        action()
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return False
    messages.success(request, success)
    return True


@specialist
def create(request, policy_pk):
    policy = get_object_or_404(Policy.objects.select_related("product", "beneficiary"), pk=policy_pk)
    form = OpenClaimForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        claim = services.create_claim(policy, **form.cleaned_data)
        messages.success(request, f"{claim.code} da'vosi ochildi.")
        return redirect("claims:detail", pk=claim.pk)
    return render(request, "claims/create.html", {"form": form, "policy": policy,
                                                  "existing": policy.claims.all()})


@specialist
@require_POST
def save_facts(request, pk):
    claim = get_object_or_404(visible_claims(request.user), pk=pk)
    facts = {f.field: f for f in ClaimFact.objects.filter(claim=claim)}
    form = FactsForm(request.POST, claim=claim, facts=facts)
    if not form.is_valid():
        for key, errors in form.errors.items():
            label = form.fields[key].label if key in form.fields else ""
            messages.error(request, f"{label}: {' '.join(errors)}")
        ctx = {"claim": claim, "tabs": _tabs(request.user), "tab": "facts", "can_edit": True, "mine": True,
               "facts_form": form, "loans": LoanDebt.objects.filter(claim=claim), "loan_form": LoanForm(),
               "is_specialist": True, "payout": services.payout(claim), "bot": active_bot(),
               "assign_form": AssignForm(initial={"user": claim.assigned_to_id})}
        return render(request, "claims/detail.html", ctx, status=422)
    if _try(request, lambda: services.save_facts(claim, form.values(), form.confirmed()), "Ma'lumotlar saqlandi."):
        checks.run(claim)
    return _go(pk, "facts")


@specialist
def loan_edit(request, pk, loan_pk=None):
    claim = get_object_or_404(visible_claims(request.user), pk=pk)
    loan = get_object_or_404(LoanDebt, pk=loan_pk, claim=claim) if loan_pk else LoanDebt()
    form = LoanForm(request.POST or None, instance=loan)
    if request.method == "POST" and form.is_valid():
        if _try(request, lambda: services.save_loan(claim, form.save(commit=False)), "Qarz saqlandi."):
            checks.run(claim)
        return _go(pk, "facts")
    return render(request, "claims/loan.html", {"form": form, "claim": claim, "loan": loan if loan_pk else None})


@specialist
@require_POST
def loan_delete(request, pk, loan_pk):
    claim = get_object_or_404(visible_claims(request.user), pk=pk)
    get_object_or_404(LoanDebt, pk=loan_pk, claim=claim)
    _try(request, lambda: services.delete_loan(claim, loan_pk), "Qarz o'chirildi.")
    return _go(pk, "facts")


@role_required(Role.SPECIALIST, Role.SECRETARY)
@require_POST
def note(request, pk):
    claim = get_object_or_404(visible_claims(request.user), pk=pk)
    form = NoteForm(request.POST)
    if form.is_valid():
        _try(request, lambda: services.add_note(claim, form.cleaned_data["text"], form.cleaned_data["kind"]),
             "Izoh qo'shildi.")
    else:
        messages.error(request, "Izoh matnini yozing.")
    return _go(pk, "history")


@specialist
@require_POST
def assign(request, pk):
    claim = get_object_or_404(visible_claims(request.user), pk=pk)
    form = AssignForm(request.POST)
    if form.is_valid():
        _try(request, lambda: services.assign(claim, form.cleaned_data["user"]), "Da'vo biriktirildi.")
    return redirect("claims:detail", pk=pk)


@specialist
def applicant(request, pk):
    claim = get_object_or_404(visible_claims(request.user), pk=pk)
    form = ApplicantForm(request.POST or None, instance=claim.applicant or Party(),
                         initial={"relation": claim.applicant_relation})
    if request.method == "POST" and form.is_valid():
        _try(request, lambda: services.save_applicant(claim, form.save(commit=False), form.cleaned_data["relation"]),
             "Ariza beruvchi ma'lumotlari saqlandi.")
        return redirect("claims:detail", pk=pk)
    return render(request, "claims/applicant.html", {"form": form, "claim": claim})


@specialist
@require_POST
def run_checks(request, pk):
    claim = get_object_or_404(visible_claims(request.user), pk=pk)
    checks.run(claim)
    messages.success(request, "Tekshiruvlar bajarildi.")
    return _go(pk, "checks")


@specialist
@require_POST
def override(request, pk):
    claim = get_object_or_404(visible_claims(request.user), pk=pk)
    get_object_or_404(CheckResult, claim=claim, rule_code=request.POST.get("rule", ""))
    _try(request, lambda: checks.override(claim, request.POST["rule"], request.POST.get("reason", "")),
         "Asos saqlandi.")
    return _go(pk, "checks")


@specialist
@require_POST
def exclusions(request, pk):
    claim = get_object_or_404(visible_claims(request.user), pk=pk)
    if _try(request, lambda: checks.tick_exclusions(claim, request.POST.getlist("item")), "Istisnolar saqlandi."):
        checks.run(claim)
    return _go(pk, "checks")


@specialist
def pending(request):
    actions = PendingAction.objects.select_related("claim", "created_by")
    waiting = [a for a in actions.filter(status="waiting") if works_on(request.user, a.claim)]
    return render(request, "claims/pending.html", {"waiting": waiting,
                                                   "decided": actions.exclude(status="waiting")[:20]})


@specialist
@require_POST
def pending_decide(request, pk):
    get_object_or_404(PendingAction, pk=pk)
    confirm = request.POST.get("decision") == "confirm"
    _try(request, lambda: services.decide_action(pk, confirm),
         "Eslatma yuborilmoqda." if confirm else "Taklif rad etildi.")
    return redirect("claims:pending")
