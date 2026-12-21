import logging

from celery import shared_task
from django.db import transaction

from apps.tenants.context import tenant_context

from .extraction import extract
from .models import Document
from .ocr import detect_language, read_text

log = logging.getLogger(__name__)


@shared_task(time_limit=900, soft_time_limit=840)
def recognise(document_id):
    from . import services

    document = Document.all_tenants.select_related("tenant").filter(pk=document_id).first()
    if document is None or document.ocr_status == Document.Ocr.DONE:
        return
    with tenant_context(document.tenant):
        status, text = Document.Ocr.DONE, ""
        try:
            with document.file.open("rb") as f:
                text = read_text(f.read(), document.mime)
        except Exception as exc:  # a file we cannot read must not block the claim
            log.warning("recognition of document %s failed: %s", document.pk, type(exc).__name__)
            status = Document.Ocr.FAILED
        with transaction.atomic():
            document = Document.objects.select_for_update().get(pk=document_id)
            document.ocr_status, document.ocr_text = status, text
            document.ocr_lang = detect_language(text)
            document.extracted = extract(document.doc_type, text)
            document.save()
            services.apply_extraction(document)
        if document.intake_item_id:
            from apps.intake.services import refresh_match

            refresh_match(document.intake_item)
