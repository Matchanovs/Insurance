from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import role_required
from apps.audit.services import record
from apps.claims.access import visible_claims
from apps.claims.models import Status
from apps.core.forms import MoneyField, TenantForm
from apps.tenants.context import require_tenant

from . import services
from .export import build

finance = role_required(Role.FINANCE)
EXPORTERS = (Role.SPECIALIST, Role.SECRETARY, Role.FINANCE)


class PaymentForm(TenantForm):
    amount = MoneyField(label="Summa (so'm)")
    paid_at = forms.DateField(label="To'lov sanasi")
    payment_order_no = forms.CharField(label="To'lov topshirig'i raqami", max_length=50)
    comment = forms.CharField(label="Izoh", max_length=300, required=False)


class PeriodForm(TenantForm):
    start = forms.DateField(label="Dan")
    end = forms.DateField(label="Gacha")

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["start"] > data["end"]:
            raise forms.ValidationError("Boshlanish sanasi tugash sanasidan keyin.")
        return data


@finance
def queue(request):
    claims = visible_claims(request.user)
    return render(request, "finance/queue.html", {
        "to_pay": claims.filter(status=Status.APPROVED).order_by("status_since"),
        "to_close": claims.filter(status__in=[Status.PAID, Status.REJECTED]).order_by("status_since")})


@finance
def pay(request, claim_pk):
    claim = get_object_or_404(visible_claims(request.user), pk=claim_pk, status=Status.APPROVED)
    form = PaymentForm(request.POST or None, initial={"amount": claim.payout_amount, "paid_at": timezone.localdate()})
    if request.method == "POST" and form.is_valid():
        try:
            services.register_payment(claim, **form.cleaned_data)
            messages.success(request, f"{claim.code}: to'lov kiritildi.")
            return redirect("finance:queue")
        except ValidationError as exc:
            form.add_error(None, exc)
    return render(request, "finance/pay.html", {"claim": claim, "form": form})


@finance
@require_POST
def close(request, claim_pk):
    claim = get_object_or_404(visible_claims(request.user), pk=claim_pk)
    try:
        services.close(claim)
        messages.success(request, f"{claim.code} yopildi.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("finance:queue")


@role_required(*EXPORTERS, Role.VIEWER)
def reports(request):
    today = timezone.localdate()
    may_export = request.user.has_role(*EXPORTERS)  # the file holds names, dashboards do not
    form = PeriodForm(request.GET if "start" in request.GET else None,
                      initial={"start": today.replace(day=1), "end": today})
    if may_export and form.is_bound and form.is_valid():
        d = form.cleaned_data
        data = build(d["start"], d["end"])
        record("report.exported", require_tenant(), after={"start": d["start"], "end": d["end"]})
        response = HttpResponse(
            data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response["Content-Disposition"] = f'attachment; filename="hisobot-{d["start"]}-{d["end"]}.xlsx"'
        return response
    return render(request, "finance/reports.html", {"form": form, "stats": services.statistics(),
                                                    "may_export": may_export})
