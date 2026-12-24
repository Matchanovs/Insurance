from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.models import Role
from apps.accounts.permissions import role_required
from apps.audit.services import record

from .forms import MappingForm, UploadForm
from .importer import ImportError_, guess_mapping, header_and_preview
from .models import ImportMapping, Policy, PolicyImport
from .services import search_policies
from .tasks import import_policies

readers = role_required(Role.SPECIALIST, Role.SECRETARY, Role.FINANCE)
importers = role_required(Role.SPECIALIST)


@readers
def policy_list(request):
    q = request.GET.get("q", "").strip()
    page = Paginator(search_policies(q), 50).get_page(request.GET.get("page"))
    return render(request, "policies/list.html", {"page": page, "q": q})


@readers
def policy_detail(request, pk):
    policy = get_object_or_404(Policy.objects.select_related("product", "beneficiary"), pk=pk)
    return render(request, "policies/detail.html", {"policy": policy})


@importers
def import_start(request):
    form = UploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["file"]
        try:
            header_and_preview(upload, upload.name)
        except ImportError_ as exc:
            form.add_error("file", str(exc))
        else:
            upload.seek(0)
            job = PolicyImport.objects.create(product=form.cleaned_data["product"], file=upload,
                                              filename=upload.name[-200:])
            return redirect("policies:import", pk=job.pk)
    return render(request, "policies/import_start.html", {"form": form, "jobs": PolicyImport.objects.all()[:10]})


@importers
def import_job(request, pk):
    job = get_object_or_404(PolicyImport.objects.select_related("product"), pk=pk)
    if job.status != PolicyImport.Status.MAPPING:
        return render(request, "policies/import_report.html", {"job": job})
    try:
        with job.file.open("rb") as f:
            header, preview = header_and_preview(f, job.filename)
    except ImportError_ as exc:
        messages.error(request, str(exc))
        return redirect("policies:import_start")
    remembered = ImportMapping.objects.filter(product=job.product).first()
    initial = guess_mapping(header, remembered.mapping if remembered else None)
    form = MappingForm(request.POST or None, header=header, initial=initial)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            job = PolicyImport.objects.select_for_update().get(pk=pk)
            if job.status == PolicyImport.Status.MAPPING:
                job.mapping = {k: v for k, v in form.cleaned_data.items() if v}
                job.status = PolicyImport.Status.RUNNING
                job.save()
                record("policies.import_started", job)
                transaction.on_commit(lambda: import_policies.delay(str(job.pk)))
        return redirect("policies:import", pk=job.pk)
    return render(request, "policies/import_mapping.html", {"job": job, "form": form, "header": header,
                                                            "preview": preview})
