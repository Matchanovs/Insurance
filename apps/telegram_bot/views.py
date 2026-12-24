import json

from aiogram.types import Update
from asgiref.sync import async_to_sync
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.crypto import constant_time_compare
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import role_required
from apps.claims.access import visible_claims

from . import services
from .models import TelegramBot
from .webhook import find_bot


@role_required(Role.ADMIN)
@require_POST
def test_bot(request, pk):
    try:
        username = services.check_bot(get_object_or_404(TelegramBot, pk=pk))
        messages.success(request, f"Bot ulandi: @{username}")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("configuration:bots_edit", pk=pk)


@role_required(Role.SPECIALIST)
@require_POST
def make_link(request, claim_pk):
    claim = get_object_or_404(visible_claims(request.user), pk=claim_pk)
    try:
        services.claim_link(claim)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("claims:detail", pk=claim_pk)


@role_required(Role.SPECIALIST)
@require_POST
def remind(request, claim_pk):
    claim = get_object_or_404(visible_claims(request.user), pk=claim_pk)
    try:
        services.send_reminder(claim)
        messages.success(request, "Eslatma yuborilmoqda.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("claims:detail", pk=claim_pk)


@login_required
def connect_staff(request):
    link = None
    if request.method == "POST":
        try:
            link = services.staff_link()
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
    return render(request, "telegram/connect.html", {"link": link})


@csrf_exempt
@require_POST
def webhook(request, pk):
    """Used instead of the bot service when TELEGRAM_MODE=webhook."""
    bot = find_bot(pk) if settings.TELEGRAM_MODE == "webhook" else None
    secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if bot is None or not constant_time_compare(secret, services.webhook_secret(bot)):
        raise Http404
    from .runner import make_bot, make_dispatcher

    @async_to_sync
    async def feed():
        client = make_bot(bot.bot_token)
        try:
            update = Update.model_validate(json.loads(request.body), context={"bot": client})
            await make_dispatcher(bot.pk).feed_update(client, update)
        finally:
            await client.session.close()

    feed()
    return HttpResponse("ok")
