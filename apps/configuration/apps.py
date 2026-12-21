from django.apps import AppConfig


class ConfigurationConfig(AppConfig):
    name = "apps.configuration"

    def ready(self):
        from apps.tenants.context import require_tenant

        from . import schema
        from .sections import Section, register

        def apply(data):
            from apps.tenants.models import Tenant

            tenant = require_tenant()
            tenant.settings = data
            Tenant.objects.filter(pk=tenant.pk).update(settings=data)

        register(Section(
            key="settings", label="Umumiy sozlamalar", read=schema.all_settings,
            validate=schema.validate_settings, apply=apply,
            label_for=lambda path: schema.BY_KEY[path[0]].label if path[0] in schema.BY_KEY else str(path[0]),
        ))
