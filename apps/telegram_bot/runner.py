"""Connects aiogram to the conversation in flow.py."""
import asyncio
import logging
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)
from asgiref.sync import sync_to_async
from django.conf import settings
from django.db import close_old_connections

from apps.tenants.context import tenant_context

from .flow import Incoming, handle
from .models import TelegramBot
from .services import digest

log = logging.getLogger(__name__)
ALIVE = Path("/tmp/bot-alive")  # noqa: S108 (the health check of the container looks at its age)


def make_bot(token) -> Bot:
    return Bot(token, session=AiohttpSession(api=TelegramAPIServer.from_base(settings.TELEGRAM_API)))


def _run_flow(bot_pk, incoming):
    close_old_connections()
    row = TelegramBot.all_tenants.select_related("tenant").filter(pk=bot_pk, is_active=True).first()
    if row is None or not row.tenant.is_active:
        return []
    with tenant_context(row.tenant, None, "telegram"):
        return handle(incoming)


async def _answer(bot, chat_id, replies):
    for r in replies:
        markup = None
        if r.ask_contact:
            markup = ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True, keyboard=[
                [KeyboardButton(text="📱 Raqamimni yuborish", request_contact=True)]])
        elif r.buttons:
            markup = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=t[:60], callback_data=d)] for t, d in r.buttons])
        elif r.remove_keyboard:
            markup = ReplyKeyboardRemove()
        await bot.send_message(chat_id, r.text, reply_markup=markup)


async def _process(bot, bot_pk, incoming):
    try:
        replies = await sync_to_async(_run_flow)(bot_pk, incoming)
    except Exception as exc:
        log.exception("telegram message failed: %s", type(exc).__name__)
        from .flow import Reply

        replies = [Reply("Kechirasiz, xatolik yuz berdi. Birozdan keyin qayta urinib ko'ring.")]
    try:
        await _answer(bot, incoming.chat_id, replies)
    except TelegramAPIError as exc:
        log.warning("telegram reply failed: %s", type(exc).__name__)


async def _download(bot, message) -> tuple[bytes | None, str, str]:
    """-> (data, file name, error text)"""
    limit = min(settings.MAX_UPLOAD_MB, 20) * 1024 * 1024  # Telegram itself gives bots at most 20 MB
    if message.photo:
        item, name = message.photo[-1], "telegram-rasm.jpg"
    else:
        item, name = message.document, message.document.file_name or "telegram-fayl"
    if (item.file_size or 0) > limit:
        return None, name, f"Fayl {limit // 1024 // 1024} MB dan katta. Kichikroq fayl yoki rasm yuboring."
    try:
        info = await bot.get_file(item.file_id)
        data = await bot.download_file(info.file_path, timeout=60)
        return data.read(), name, ""
    except (TelegramAPIError, TimeoutError, OSError):
        return None, name, "Faylni yuklab bo'lmadi. Qayta yuboring."


def make_dispatcher(bot_pk) -> Dispatcher:
    dp = Dispatcher()

    @dp.message(F.chat.type == "private")
    async def on_message(message: Message, bot: Bot):
        m = Incoming(chat_id=message.chat.id, user_id=message.from_user.id if message.from_user else 0,
                     text=(message.text or "")[:1000], album=message.media_group_id or "")
        if message.contact:
            m.contact_phone, m.contact_user_id = message.contact.phone_number, message.contact.user_id
        elif message.photo or message.document:
            m.file, m.file_name, m.file_error = await _download(bot, message)
        elif message.video or message.voice or message.audio or message.sticker or message.video_note:
            m.file_error = "Faqat rasm yoki PDF fayl yuboring."
        await _process(bot, bot_pk, m)

    @dp.callback_query()
    async def on_button(query: CallbackQuery, bot: Bot):
        try:
            await query.answer()
        except TelegramAPIError:
            pass
        if query.message:
            await _process(bot, bot_pk, Incoming(chat_id=query.message.chat.id, user_id=query.from_user.id,
                                                 button=query.data or ""))

    return dp


async def poll_bot(bot_pk, token):
    """Runs one company's bot until cancelled; restarts after errors."""
    while True:
        bot = make_bot(token)
        try:
            await bot.delete_webhook()
            await make_dispatcher(bot_pk).start_polling(bot, handle_signals=False, close_bot_session=False,
                                                        allowed_updates=["message", "callback_query"])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("bot %s stopped: %s", bot_pk, type(exc).__name__)
            await _save_error(bot_pk, "Token noto'g'ri" if type(exc).__name__ == "TelegramUnauthorizedError"
                              else "Telegram bilan aloqa yo'q")
        finally:
            await bot.session.close()
        await asyncio.sleep(30)


@sync_to_async
def _save_error(bot_pk, text):
    close_old_connections()
    TelegramBot.all_tenants.filter(pk=bot_pk).update(last_error=text)


@sync_to_async
def _wanted():
    close_old_connections()
    return {(b.pk, digest(b.bot_token)): b.bot_token
            for b in TelegramBot.all_tenants.filter(is_active=True, tenant__is_active=True)}


async def run_all(refresh_seconds=15):
    """One polling task per active bot; follows changes made in the admin pages without a restart."""
    tasks = {}
    try:
        while True:
            ALIVE.touch()
            wanted = await _wanted()
            for key in [k for k in tasks if k not in wanted]:
                tasks.pop(key).cancel()
            for key, token in wanted.items():
                if key not in tasks:
                    log.info("starting bot %s", key[0])
                    tasks[key] = asyncio.create_task(poll_bot(key[0], token))
            await asyncio.sleep(refresh_seconds)
    finally:
        for task in tasks.values():
            task.cancel()
