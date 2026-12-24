import logging

from celery import shared_task
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.claims.models import Claim, Status
from apps.claims.services import reminder_due
from apps.configuration.schema import get_setting
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .services import active_bot, missing_text, send_reminder

log = logging.getLogger(__name__)


@shared_task
def send_due_reminders(now=None):
    if not 9 <= timezone.localtime(now).hour < 20:  # not at night
        return 0
    count = 0
    for tenant in Tenant.objects.filter(is_active=True):
        with tenant_context(tenant):
            if not get_setting("auto_reminder") or active_bot() is None:
                continue
            for claim in Claim.objects.filter(status=Status.DOCS_COLLECTING,
                                              applicant__telegram_chat_id__isnull=False).select_related("applicant"):
                if reminder_due(claim, now) and missing_text(claim):
                    try:
                        send_reminder(claim, automatic=True)
                        count += 1
                    except ValidationError:
                        log.info("reminder for %s skipped", claim.code)
    return count
