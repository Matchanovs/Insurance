from django.apps import AppConfig


class ProtocolsConfig(AppConfig):
    name = "apps.protocols"

    def ready(self):
        from django.db import transaction

        from apps.events.services import handles

        @handles("protocol.created")
        def preview(event):
            from .tasks import make_pdf

            transaction.on_commit(lambda: make_pdf.delay(event.payload["document"]))
