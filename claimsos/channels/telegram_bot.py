"""Connects TelegramFlow to a real Telegram bot (python-telegram-bot, long polling)."""
from __future__ import annotations

import asyncio
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters)

from ..service import ClaimsService
from .telegram_flow import Out, TelegramFlow

log = logging.getLogger(__name__)
MAX_TG_TEXT = 4000


def _markup(out: Out):
    if not out.buttons:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(label[:60], callback_data=data[:64]) for label, data in row] for row in out.buttons])


async def _send(update: Update, outs: list[Out]) -> None:
    chat = update.effective_chat
    for out in outs:
        text = out.text
        while len(text) > MAX_TG_TEXT:
            await chat.send_message(text[:MAX_TG_TEXT])
            text = text[MAX_TG_TEXT:]
        await chat.send_message(text, reply_markup=_markup(out))


def build_application(service: ClaimsService) -> Application:
    flow = TelegramFlow(service)
    lock = asyncio.Lock()   # one update at a time keeps the SQLite state simple

    def who(update: Update) -> tuple[str, str | None]:
        u = update.effective_user
        return str(update.effective_chat.id), (u.full_name if u else None)

    async def run(update: Update, fn, *args):
        async with lock:
            outs = await asyncio.to_thread(fn, *args)
        await _send(update, outs)

    async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        chat, name = who(update)
        await run(update, flow.start, chat, name)

    async def new(update: Update, ctx):
        chat, _ = who(update)
        await run(update, flow.new, chat)

    async def check(update: Update, ctx):
        chat, _ = who(update)
        await run(update, flow.check, chat)

    async def help_(update: Update, ctx):
        await _send(update, flow.help())

    async def on_file(update: Update, ctx):
        chat, name = who(update)
        msg = update.effective_message
        if msg.document:
            tg_file = await msg.document.get_file()
            filename = msg.document.file_name or "document"
            mime = msg.document.mime_type
        elif msg.photo:
            photo = msg.photo[-1]   # biggest size
            tg_file = await photo.get_file()
            filename = f"photo_{photo.file_unique_id}.jpg"
            mime = "image/jpeg"
        else:
            return
        data = bytes(await tg_file.download_as_bytearray())
        await run(update, flow.file, chat, name, filename, data, mime)

    async def on_callback(update: Update, ctx):
        q = update.callback_query
        await q.answer()
        chat, name = who(update)
        await run(update, flow.callback, chat, name, q.data or "")

    async def on_text(update: Update, ctx):
        await _send(update, flow.help())

    app = Application.builder().token(service.settings.telegram_token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("new", new))
    app.add_handler(CommandHandler("check", check))
    app.add_handler(CommandHandler("help", help_))
    app.add_handler(MessageHandler(filters.Document.ALL | filters.PHOTO, on_file))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))

    staff_chat = service.settings.telegram_staff_chat_id
    if staff_chat:
        loop_holder = {}

        async def _remember_loop(app_):
            loop_holder["loop"] = asyncio.get_running_loop()
        app.post_init = _remember_loop

        def notify_complete(claim):
            loop = loop_holder.get("loop")
            if not loop:
                return
            text = f"✅ {claim['ref']}: all documents received ({claim['channel']}, {claim['contact_name'] or claim['contact']})."
            asyncio.run_coroutine_threadsafe(app.bot.send_message(staff_chat, text), loop)

        service.on_complete.append(notify_complete)
    return app
