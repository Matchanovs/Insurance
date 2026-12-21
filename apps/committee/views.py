from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.forms import BaseInlineFormSet, inlineformset_factory
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import role_required
from apps.audit.services import record
from apps.claims.access import visible_claims
from apps.claims.models import Status
from apps.core.forms import TenantModelForm
from apps.policies.models import Product

from . import services
from .models import CommitteeConfig, CommitteeMember

members_only = role_required(Role.COMMITTEE, Role.SECRETARY)


class ConfigForm(TenantModelForm):
    class Meta:
        model = CommitteeConfig
        fields = ["finance_director_short_name", "chief_accountant_short_name", "control_person_short_name"]


class MemberForm(TenantModelForm):
    class Meta:
        model = CommitteeMember
        fields = ["user", "role", "order", "required"]

    def clean_user(self):
        user = self.cleaned_data["user"]
        if not user.has_role(Role.COMMITTEE, Role.SECRETARY):
            raise forms.ValidationError("Avval xodimga «Qo'mita a'zosi» rolini bering.")
        return user


class MemberFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        rows = [f.cleaned_data for f in self.forms if f.cleaned_data and not f.cleaned_data.get("DELETE")]
        if not any(self.errors) and sum(r["role"] == "chair" for r in rows) != 1:
            raise forms.ValidationError("Qo'mitada aynan bitta rais bo'lishi kerak.")


Members = inlineformset_factory(CommitteeConfig, CommitteeMember, form=MemberForm, formset=MemberFormSet, extra=3)


def _describe(config):
    return {"a'zolar": [f"{m.order}. {m.user.full_name}: {m.get_role_display()}{'' if m.required else ', ixtiyoriy'}"
                        for m in config.members.select_related("user")]}


@role_required(Role.ADMIN)
def configure(request):
    products = list(Product.objects.all())
    product = next((p for p in products if str(p.pk) == request.GET.get("product")), products[0] if products else None)
    if product is None:
        messages.error(request, "Avval mahsulot qo'shing.")
        return redirect("configuration:index")
    config, _ = CommitteeConfig.objects.get_or_create(product=product)
    form = ConfigForm(request.POST or None, instance=config)
    members = Members(request.POST or None, instance=config, queryset=CommitteeMember.objects.filter(config=config))
    if request.method == "POST" and form.is_valid() and members.is_valid():
        with transaction.atomic():
            before = _describe(config)
            form.save()
            members.save()
            record("committee.configured", config, before=before, after=_describe(config))
        messages.success(request, "Qo'mita tarkibi saqlandi.")
        return redirect(f"{reverse('configuration:committee')}?product={product.pk}")
    return render(request, "committee/configure.html", {
        "form": form, "members": members, "products": products, "product": product})


@members_only
def queue(request):
    waiting, voted = [], []
    for claim in visible_claims(request.user).filter(status=Status.COMMITTEE_REVIEW).order_by("status_since"):
        round_ = services.current_round(claim)
        claim.left = [m["name"] for m in services.waiting_for(round_)] if round_ else []
        mine = services.member_of(round_, request.user)
        has_voted = round_ and round_.votes.filter(member=request.user).exists()
        (waiting if mine and not has_voted else voted).append(claim)
    return render(request, "committee/queue.html", {"waiting": waiting, "voted": voted})


@members_only
@require_POST
def vote(request, claim_pk):
    claim = get_object_or_404(visible_claims(request.user), pk=claim_pk)
    choice = request.POST.get("vote")
    if choice not in ("approve", "return", "reject"):
        messages.error(request, "Ovozni tanlang.")
        return redirect("claims:detail", pk=claim_pk)
    try:
        services.vote(claim, choice, request.POST.get("comment", ""), request.POST.get("reason_code", ""))
        messages.success(request, "Ovozingiz qabul qilindi.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect(reverse("claims:detail", args=[claim_pk]) + "?tab=committee")
    # after a return the member no longer sees the claim
    return redirect("committee:queue")


@role_required(Role.SPECIALIST)
@require_POST
def send(request, claim_pk):
    claim = get_object_or_404(visible_claims(request.user), pk=claim_pk)
    try:
        services.send(claim)
        messages.success(request, "Da'vo qo'mitaga yuborildi.")
        return redirect("claims:detail", pk=claim_pk)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect(reverse("claims:detail", args=[claim_pk]) + "?tab=checks")


@role_required(Role.SPECIALIST, Role.SECRETARY, Role.COMMITTEE, Role.FINANCE)
def signature_sheet(request, claim_pk):
    claim = get_object_or_404(visible_claims(request.user).exclude(protocol_number=""), pk=claim_pk)
    round_ = services.current_round(claim)
    votes = {str(v.member_id): v for v in round_.votes.all()} if round_ else {}
    rows = [{**m, "vote": votes.get(m["user"])} for m in round_.members] if round_ else []
    frozen = claim.protocols.filter(kind="frozen").first()
    return render(request, "committee/signature_sheet.html", {"claim": claim, "rows": rows, "frozen": frozen})
