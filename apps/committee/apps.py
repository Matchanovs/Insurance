from django.apps import AppConfig


class CommitteeAppConfig(AppConfig):
    name = "apps.committee"

    def ready(self):
        from django.core.exceptions import ValidationError

        from apps.claims.models import Status
        from apps.claims.services import condition

        from .models import CommitteeRound

        def needs(outcome):
            def check(claim, comment):
                if not CommitteeRound.objects.filter(claim=claim, round_no=claim.round_no, outcome=outcome).exists():
                    raise ValidationError("Bu holatga faqat qo'mita ovozi bilan o'tiladi.")
            return check

        for status, outcome in ((Status.UNDER_REVIEW, "returned"), (Status.REJECTED, "rejected"),
                                (Status.APPROVED, "approved")):
            condition(Status.COMMITTEE_REVIEW, status)(needs(outcome))
