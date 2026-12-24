"""What happens after a claim changed: notifications for staff (web, and Telegram when connected)."""
from django.conf import settings
from django.urls import reverse

from apps.accounts.models import Role, User
from apps.events.services import emit, handles, notify

from .models import Claim, Status


def _tell(users, text, claim, event):
    url = reverse("claims:detail", args=[claim.pk])
    for user in users:
        if user is None or not user.is_active:
            continue
        created = notify(user, text, url, event)
        if user.telegram_chat_id and created:
            # code and link only: no personal data in a staff member's chat
            emit("telegram.send", chat_id=user.telegram_chat_id, text=f"{text}\n{settings.SITE_URL}{url}")


def _claim(event):
    return Claim.objects.select_related("assigned_to").get(pk=event.payload["claim"])


def _with_role(*roles):
    return [u for u in User.in_tenant().filter(is_active=True) if u.has_role(*roles)]


@handles("claim.status_changed")
def status_changed(event):
    claim, to = _claim(event), event.payload["to_status"]
    if to == Status.COMMITTEE_REVIEW:
        round_ = claim.rounds.filter(round_no=claim.round_no).first()
        ids = [m["user"] for m in round_.members] if round_ else []
        _tell(User.in_tenant().filter(pk__in=ids), f"{claim.code}: qo'mita ovozi kutilmoqda", claim, event)
    elif to == Status.UNDER_REVIEW and event.payload["from_status"] == Status.COMMITTEE_REVIEW:
        _tell([claim.assigned_to], f"{claim.code}: qo'mita izoh bilan qaytardi", claim, event)
    elif to == Status.UNDER_REVIEW:
        _tell([claim.assigned_to], f"{claim.code}: hujjatlar to'liq, ko'rib chiqishni boshlang", claim, event)
    elif to == Status.APPROVED:
        people = {u.pk: u for u in [*_with_role(Role.FINANCE), claim.assigned_to] if u}
        _tell(people.values(), f"{claim.code}: qo'mita tasdiqladi, to'lov kutilmoqda", claim, event)
    elif to == Status.REJECTED:
        _tell([claim.assigned_to], f"{claim.code}: qo'mita rad etdi", claim, event)


@handles("claim.assigned")
def assigned(event):
    _tell(User.in_tenant().filter(pk=event.payload["user"]), f"{event.payload['code']} sizga biriktirildi",
          _claim(event), event)


@handles("claim.documents_received")
def documents_received(event):
    claim = _claim(event)
    from apps.events.models import Notification

    # one unread notice per claim is enough, however many photos arrive
    text = f"{claim.code}: yangi hujjat keldi"
    if claim.assigned_to and not Notification.objects.filter(user=claim.assigned_to, text=text, read_at=None).exists():
        _tell([claim.assigned_to], text, claim, event)


@handles("intake.received")
def intake_received(event):
    url = reverse("intake:detail", args=[event.payload["item"]])
    for user in _with_role(Role.SPECIALIST):
        notify(user, "Bankdan yangi xat keldi", url, event)
