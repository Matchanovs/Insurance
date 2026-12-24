from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import role_required
from apps.claims.access import visible_claims

from . import services, signing
from .models import Document

INLINE = {"application/pdf", "image/jpeg", "image/png"}


def _document(user, pk):
    document = get_object_or_404(Document.objects.select_related("claim", "intake_item"), pk=pk)
    if document.claim_id:
        get_object_or_404(visible_claims(user), pk=document.claim_id)
    elif not user.has_role(Role.SPECIALIST):
        raise Http404
    return document


@login_required
def file(request, kind, pk, token):
    if not signing.check(kind, pk, request.user, token):
        return render(request, "error.html", {
            "code": 403, "text": "Havola muddati tugagan. Sahifani yangilab, faylni qaytadan oching."}, status=403)
    if kind == "document":
        obj = _document(request.user, pk)
        field, name, mime = obj.file, obj.original_name, obj.mime
    elif kind in ("protocol", "protocol-pdf"):
        from apps.protocols.models import ProtocolDocument

        obj = get_object_or_404(ProtocolDocument, pk=pk)
        claim = get_object_or_404(visible_claims(request.user), pk=obj.claim_id)
        pdf = kind == "protocol-pdf"
        field = obj.pdf if pdf else obj.file
        if not field:
            raise Http404
        mime = "application/pdf" if pdf else \
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        name = f"{claim.code}-bayonnoma.{'pdf' if pdf else 'docx'}"
    else:
        raise Http404
    try:
        handle = field.open("rb")
    except FileNotFoundError as exc:
        raise Http404 from exc
    response = FileResponse(handle, content_type=mime, filename=name,
                            as_attachment="download" in request.GET or mime not in INLINE)
    response["Cache-Control"] = "private, no-store"
    if mime != "application/pdf":  # the browser's PDF viewer needs its own resources
        response["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:"
    return response


def _back(document):
    return redirect(reverse("claims:detail", args=[document.claim_id]) + "?tab=documents")


@role_required(Role.SPECIALIST)
def detail(request, pk):
    document = _document(request.user, pk)
    items = services.checklist_items(document.claim) if document.claim else []
    return render(request, "documents/detail.html", {
        "document": document, "items": items, "claim": document.claim,
        "url": signing.file_url("document", document.pk, request.user)})


@role_required(Role.SPECIALIST)
@require_POST
def upload(request, claim_pk):
    claim = get_object_or_404(visible_claims(request.user), pk=claim_pk)
    good = 0
    for f in request.FILES.getlist("files")[:30]:
        try:
            services.upload(claim, f.read(), f.name, request.POST.get("doc_type", ""))
            good += 1
        except ValidationError as exc:
            messages.error(request, f"{f.name}: {' '.join(exc.messages)}")
    if good:
        messages.success(request, f"{good} ta fayl yuklandi. Matni fonda o'qilmoqda.")
    elif not request.FILES:
        messages.error(request, "Fayl tanlanmagan.")
    return redirect(reverse("claims:detail", args=[claim.pk]) + "?tab=documents")


@role_required(Role.SPECIALIST)
@require_POST
def review(request, pk):
    document = _document(request.user, pk)
    p = request.POST
    try:
        if p.get("action") == "type":
            services.set_type(pk, p.get("doc_type", ""))
        else:
            services.review(pk, p.get("action") == "accept", p.get("reason", ""), p.get("doc_type"))
        messages.success(request, "Saqlandi.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("documents:detail", pk=pk)
    return _back(document)
