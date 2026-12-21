from django.apps import AppConfig


class DocumentsConfig(AppConfig):
    name = "apps.documents"

    def ready(self):
        from django.core.exceptions import ValidationError
        from django.db import transaction

        from apps.claims.models import Status
        from apps.claims.services import condition
        from apps.configuration.sections import Section, register
        from apps.events.services import handles

        from . import checklists, services

        register(Section("checklists", "Hujjatlar ro'yxati", checklists.read, checklists.validate, checklists.apply,
                         checklists.label_for, checklists.dry_run))

        @condition(Status.DOCS_COLLECTING, Status.UNDER_REVIEW)
        def complete(claim, comment):
            missing = services.missing_items(claim)
            if missing:
                raise ValidationError("Hujjatlar to'liq emas: " + ", ".join(i.label for i in missing))

        @handles("document.uploaded")
        def start_ocr(event):
            from .tasks import recognise

            transaction.on_commit(lambda: recognise.delay(event.payload["document"]))
