import logging

from celery import shared_task
from django.core.cache import cache

from apps.tenants.context import tenant_context

from .models import Mailbox
from .services import poll

log = logging.getLogger(__name__)


@shared_task
def poll_mailboxes():
    for pk in Mailbox.all_tenants.filter(is_active=True, tenant__is_active=True).values_list("pk", flat=True):
        poll_mailbox.delay(str(pk))


@shared_task
def poll_mailbox(pk):
    key = f"poll:{pk}"
    if not cache.add(key, 1, 600):  # still busy with the previous round
        return
    try:
        box = Mailbox.all_tenants.select_related("tenant").filter(pk=pk, is_active=True).first()
        if box:
            with tenant_context(box.tenant, None, "email"):
                poll(box)
    finally:
        cache.delete(key)
