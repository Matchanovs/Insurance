import logging

from celery import shared_task
from django.core.files.base import ContentFile

from apps.tenants.context import tenant_context

from .docx import to_pdf
from .models import ProtocolDocument

log = logging.getLogger(__name__)


@shared_task(time_limit=200, soft_time_limit=180)
def make_pdf(document_id):
    document = ProtocolDocument.all_tenants.select_related("tenant").filter(pk=document_id).first()
    if document is None or document.pdf:
        return
    with tenant_context(document.tenant):
        try:
            with document.file.open("rb") as f:
                pdf = to_pdf(f.read())
        except Exception as exc:  # preview only: the Word file stays available
            log.warning("preview of protocol %s failed: %s", document.pk, type(exc).__name__)
            document.pdf_failed = True
            document.save(update_fields=["pdf_failed"])
            return
        document.pdf.save("protocol.pdf", ContentFile(pdf), save=False)
        document.save(update_fields=["pdf"])
