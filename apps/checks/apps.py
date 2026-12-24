from django.apps import AppConfig


class ChecksConfig(AppConfig):
    name = "apps.checks"

    def ready(self):
        from apps.claims.models import Status
        from apps.claims.services import condition
        from apps.configuration.sections import Section, register

        from . import services

        register(Section("rules", "Tekshiruvlar", services.config, services.validate, services.apply,
                         services.label_for, services.dry_run))
        condition(Status.UNDER_REVIEW, Status.COMMITTEE_REVIEW)(services.before_committee)
