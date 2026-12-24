import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role
from apps.accounts.permissions import check_role
from apps.audit.services import record
from apps.claims import services as claims
from apps.claims.models import Status
from apps.documents.services import missing_items
from apps.events.services import RetryLater, emit
from apps.tenants.context import current, require_tenant

from . import api, texts
from .models import LinkToken, OutgoingMessage, TelegramBot

LINK_DAYS = 14


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def active_bot():
    return TelegramBot.objects.filter(is_active=True).first()


def check_bot(bot: TelegramBot) -> str:
    """Asks Telegram who the token belongs to; saves and returns the username."""
    try:
        me = api.call(bot.bot_token, "getMe")
        if settings.TELEGRAM_MODE == "webhook" and bot.is_active:
            api.call(bot.bot_token, "setWebhook", url=f"{settings.SITE_URL}/telegram/{bot.pk}/",
                     secret_token=webhook_secret(bot), allowed_updates=["message", "callback_query"])
        else:
            api.call(bot.bot_token, "deleteWebhook")
    except api.TelegramError as exc:
        TelegramBot.objects.filter(pk=bot.pk).update(last_error=str(exc))
        raise ValidationError(str(exc)) from exc
    TelegramBot.objects.filter(pk=bot.pk).update(username=me["username"], last_error="")
    return me["username"]


def webhook_secret(bot):
    return digest(f"webhook:{bot.bot_token}:{settings.SECRET_KEY}")


def _link_url(link):
    bot = active_bot()
    if bot is None or not bot.username:
        raise ValidationError("Telegram bot ulanmagan. Administrator uni Sozlamalar bo'limida ulashi kerak.")
    return f"https://t.me/{bot.username}?start={link.token}"


def _new_link(**target):
    token = secrets.token_urlsafe(24)
    return LinkToken.objects.create(token=token, token_hash=digest(token),
                                    expires_at=timezone.now() + timedelta(days=LINK_DAYS), **target)


@transaction.atomic
def claim_link(claim) -> str:
    """The current unused link of the claim, or a new one."""
    claims.check_works_on(current().actor, claim)
    link = LinkToken.objects.filter(claim=claim, used_by_chat=None, expires_at__gt=timezone.now()).first()
    if link is None:
        link = _new_link(claim=claim)
        record("telegram.link_created", claim)
    return _link_url(link)


def existing_claim_link(claim):
    link = LinkToken.objects.filter(claim=claim, used_by_chat=None, expires_at__gt=timezone.now()).first()
    try:
        return _link_url(link) if link else None
    except ValidationError:
        return None


@transaction.atomic
def staff_link() -> str:
    user = current().actor
    LinkToken.objects.filter(user=user, used_by_chat=None).delete()
    return _link_url(_new_link(user=user))


def missing_text(claim):
    items = [i for i in missing_items(claim, accepted_only=False) if i.from_relative]
    return "\n".join(f"• {i.label}" for i in items)


def reminder_text(claim) -> str:
    return texts.render("reminder", company=require_tenant().name, claim_code=claim.code,
                        missing=missing_text(claim))


@transaction.atomic
def send_reminder(claim, text=None, automatic=False):
    claim = claims.lock(claim)
    if not automatic:
        check_role(current().actor, Role.SPECIALIST)
        claims.check_works_on(current().actor, claim)
    if claim.status != Status.DOCS_COLLECTING:
        raise ValidationError("Eslatma faqat hujjat yig'ish bosqichida yuboriladi.")
    if text is None:
        if not missing_text(claim):
            raise ValidationError("Qarindosh yuborishi kerak bo'lgan hujjat qolmagan.")
        text = reminder_text(claim)
    if not (claim.applicant and claim.applicant.telegram_chat_id):
        raise ValidationError("Ariza beruvchi hali Telegram botni ochmagan. Unga havolani yuboring.")
    if active_bot() is None:
        raise ValidationError("Telegram bot ulanmagan.")
    claim.last_reminder_at = timezone.now()
    claim.save()
    record("telegram.reminder", claim, after={"text": text, "automatic": automatic})
    message(claim, text)


def message(claim, text):
    """Queue a message to the claim's applicant, if they use the bot."""
    if claim.applicant and claim.applicant.telegram_chat_id:
        emit("telegram.send", claim=str(claim.pk), chat_id=claim.applicant.telegram_chat_id, text=text)


def message_template(claim, code, **values):
    message(claim, texts.render(code, company=require_tenant().name, claim_code=claim.code, **values))


def deliver(event):
    """Outbox handler of telegram.send."""
    if OutgoingMessage.objects.filter(event=event).exists():
        return
    bot = active_bot()
    p = event.payload
    status, error = OutgoingMessage.Status.SENT, ""
    if bot is None:
        status, error = OutgoingMessage.Status.FAILED, "Telegram bot ulanmagan"
    else:
        try:
            api.call(bot.bot_token, "sendMessage", chat_id=p["chat_id"], text=p["text"])
        except api.TelegramError as exc:
            if not exc.permanent and event.attempts < 6:
                raise RetryLater from exc
            status, error = OutgoingMessage.Status.FAILED, str(exc)
    OutgoingMessage.objects.create(claim_id=p.get("claim"), event=event, chat_id=p["chat_id"], text=p["text"],
                                   status=status, error=error)
