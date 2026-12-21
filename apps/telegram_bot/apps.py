from django.apps import AppConfig


class TelegramConfig(AppConfig):
    name = "apps.telegram_bot"

    def ready(self):
        from apps.claims.models import Claim, Status
        from apps.configuration.sections import Section, register
        from apps.documents.models import ChecklistItem, Document
        from apps.events.services import handles

        from . import services, texts

        register(Section("messages", "Xabar matnlari", texts.read, texts.validate, texts.apply,
                         lambda path: texts.TEMPLATES[path[0]][0] if path[0] in texts.TEMPLATES else str(path[0])))
        handles("telegram.send")(services.deliver)

        def claim_of(event):
            return Claim.objects.select_related("applicant").get(pk=event.payload["claim"])

        @handles("claim.status_changed")
        def tell_relative(event):
            code = {Status.UNDER_REVIEW: "status_under_review", Status.APPROVED: "status_approved",
                    Status.REJECTED: "status_rejected", Status.PAID: "status_paid"}.get(event.payload["to_status"])
            # a return from the committee is internal
            if code and event.payload["from_status"] != Status.COMMITTEE_REVIEW or code in (
                    "status_approved", "status_rejected"):
                services.message_template(claim_of(event), code)

        @handles("document.rejected")
        def ask_again(event):
            document = Document.objects.get(pk=event.payload["document"])
            claim = claim_of(event)
            item = ChecklistItem.objects.filter(template__product=claim.product_id,
                                                template__claim_type=claim.claim_type, doc_type=document.doc_type,
                                                from_relative=True).first()
            if item and document.review_status == "rejected":
                services.message_template(claim, "doc_rejected", document=item.label,
                                          reason=document.rejection_reason)
