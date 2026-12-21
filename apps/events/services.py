"""Transactional outbox. Handlers may run more than once, so each must be idempotent."""
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.tenants.context import tenant_context

from .models import Notification, OutboxEvent

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 8
_handlers: dict[str, list] = {}


class RetryLater(Exception):
    """Temporary problem (network, rate limit): try the event again later."""


def handles(event_type):
    def decorator(fn):
        _handlers.setdefault(event_type, []).append(fn)
        return fn

    return decorator


def emit(event_type: str, delay: timedelta | None = None, **payload) -> OutboxEvent:
    event = OutboxEvent.objects.create(
        type=event_type, payload=payload, available_at=timezone.now() + (delay or timedelta())
    )
    if not delay:
        transaction.on_commit(_kick)
    return event


def _kick():
    from .tasks import dispatch_outbox

    try:
        dispatch_outbox.delay()
    except Exception:  # broker down: beat picks the event up later
        log.exception("could not start the outbox worker")


def process_one() -> bool:
    """Handle the oldest waiting event. Returns False when nothing is waiting."""
    with transaction.atomic():
        event = (
            OutboxEvent.all_tenants.select_for_update(skip_locked=True, of=("self",))
            .select_related("tenant")
            .filter(processed_at=None, failed=False, available_at__lte=timezone.now())
            .order_by("created_at")
            .first()
        )
        if event is None:
            return False
        with tenant_context(event.tenant):
            event.attempts += 1
            try:
                with transaction.atomic():
                    for handler in _handlers.get(event.type, []):
                        handler(event)
            except Exception as exc:
                # type only: messages may hold personal data or tokens
                event.last_error = type(exc).__name__
                event.failed = event.attempts >= MAX_ATTEMPTS
                event.available_at = timezone.now() + timedelta(seconds=min(30 * 2**event.attempts, 3600))
                log.log(logging.WARNING if isinstance(exc, RetryLater) else logging.ERROR,
                        "outbox %s %s failed (attempt %s): %s", event.type, event.pk, event.attempts,
                        type(exc).__name__, exc_info=not isinstance(exc, RetryLater))
            else:
                event.processed_at = timezone.now()
                event.last_error = ""
            event.save()
    return True


def notify(user, text, url="", event=None):
    """In-app notification; at most one per event and user."""
    if event is None:
        return Notification.objects.create(user=user, text=text[:300], url=url)
    return Notification.objects.get_or_create(event=event, user=user, defaults={"text": text[:300], "url": url})[0]
