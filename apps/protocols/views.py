from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import role_required
from apps.claims.access import visible_claims

from . import services
from .context import SAMPLE
from .forms import TemplateForm
from .models import ProtocolTemplate


def _back(pk):
    return redirect(reverse("claims:detail", args=[pk]) + "?tab=protocol")


@role_required(Role.SPECIALIST)
@require_POST
def draft(request, claim_pk):
    claim = get_object_or_404(visible_claims(request.user), pk=claim_pk)
    try:
        services.make_draft(claim)
        messages.success(request, "Bayonnoma loyihasi tayyorlandi.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return _back(claim_pk)


@role_required(Role.SPECIALIST)
@require_POST
def upload(request, claim_pk):
    claim = get_object_or_404(visible_claims(request.user), pk=claim_pk)
    f = request.FILES.get("file")
    try:
        if f is None:
            raise ValidationError("Fayl tanlanmagan.")
        services.upload_final(claim, f.read())
        messages.success(request, "Tuzatilgan bayonnoma yuklandi. Qo'mita shu faylni ko'radi.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return _back(claim_pk)


@role_required(Role.ADMIN)
def templates(request):
    form = TemplateForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            services.add_template(d["product"], d["claim_type"], d["decision"], d["file"].read(), d["note"])
            messages.success(request, "Shablon tekshirildi va amalga kiritildi.")
            return redirect("configuration:templates")
        except ValidationError as exc:
            form.add_error("file", exc)
    return render(request, "protocols/templates.html", {
        "form": form, "templates": ProtocolTemplate.objects.select_related("product", "created_by"),
        "fields": sorted(SAMPLE)})


@role_required(Role.ADMIN)
@require_POST
def activate(request, pk):
    services.activate_template(get_object_or_404(ProtocolTemplate, pk=pk).pk)
    messages.success(request, "Shablon versiyasi almashtirildi.")
    return redirect("configuration:templates")


@role_required(Role.ADMIN)
def download(request, pk):
    t = get_object_or_404(ProtocolTemplate, pk=pk)
    return FileResponse(t.file.open("rb"), as_attachment=True,
                        filename=f"shablon-{t.claim_type}-{t.decision}-v{t.version}.docx")
