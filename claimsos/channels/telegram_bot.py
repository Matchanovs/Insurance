"""Connects TelegramFlow to a real Telegram bot (python-telegram-bot, long polling)."""
from __future__ import annotations

import asyncio
import contextlib
import html
import logging
import re
import time

from pathlib import Path

from telegram import (BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup,
                      ReplyKeyboardRemove, Update)
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters)

from ..service import ClaimsService
from .telegram_flow import COMMANDS, Incoming, Out, TelegramFlow

log = logging.getLogger(__name__)
MAX_TG_TEXT = 4000
ALBUM_WAIT = 1.5   # seconds to wait for the rest of an album before answering


def _markup(out: Out):
    if out.keyboard == "remove":
        return ReplyKeyboardRemove()
    if out.keyboard and out.keyboard.startswith("contact:"):
        label = out.keyboard.split(":", 1)[1]
        return ReplyKeyboardMarkup([[KeyboardButton(label, request_contact=True)]], resize_keyboard=True,
                                   one_time_keyboard=True)
    if not out.buttons:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(label[:60], callback_data=data[:64]) for label, data in row] for row in out.buttons])


def _plain(text: str) -> str:
    return html.unescape(re.sub(r"</?[bi]>", "", text))


_file_ids: dict[tuple[str, float], str] = {}   # Telegram's id for a file already uploaded once


async def _send_document(chat, out: Out) -> None:
    path = Path(out.document)
    key = (str(path), path.stat().st_mtime)
    cached = _file_ids.get(key)
    try:
        if cached:
            await chat.send_document(cached, caption=out.text, parse_mode=ParseMode.HTML, reply_markup=_markup(out))
            return
        with path.open("rb") as fh:
            msg = await chat.send_document(fh, filename=path.name, caption=out.text, parse_mode=ParseMode.HTML,
                                           reply_markup=_markup(out))
        if msg.document:
            _file_ids[key] = msg.document.file_id
    except Exception as exc:   # the form is a help, not a step: carry on without it
        log.warning("telegram: could not send %s (%s)", path.name, str(exc)[:80])
        _file_ids.pop(key, None)


async def _send(chat, outs: list[Out]) -> None:
    """Send HTML-formatted messages; fall back to no reply link, then to plain text."""
    for out in outs:
        if out.document:
            await _send_document(chat, out)
            continue
        parts, text = [], out.text
        while len(text) > MAX_TG_TEXT:          # split long text on a line break
            cut = text.rfind("\n", 0, MAX_TG_TEXT)
            cut = cut if cut > 0 else MAX_TG_TEXT
            parts.append(text[:cut])
            text = text[cut:].lstrip("\n")
        for p in parts:
            await chat.send_message(p, parse_mode=ParseMode.HTML)
        try:
            await chat.send_message(text, parse_mode=ParseMode.HTML, reply_markup=_markup(out),
                                    reply_to_message_id=out.reply_to, allow_sending_without_reply=True)
        except BadRequest as exc:
            log.warning("telegram: send retried (%s)", str(exc)[:80])
            try:
                await chat.send_message(text, parse_mode=ParseMode.HTML, reply_markup=_markup(out))
            except BadRequest:
                await chat.send_message(_plain(text), reply_markup=_markup(out))


@contextlib.asynccontextmanager
async def _typing(chat):
    """Show "typing…" in the chat until the work is done (Telegram clears it after ~5 s).
    The loop is stopped between requests, never in the middle of one."""
    stop = asyncio.Event()

    async def loop():
        while not stop.is_set():
            try:
                await asyncio.wait_for(chat.send_chat_action(ChatAction.TYPING), timeout=5)
            except Exception:
                pass
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=4)
    asyncio.create_task(loop())
    try:
        yield
    finally:
        stop.set()


def build_application(service: ClaimsService) -> Application:
    flow = TelegramFlow(service)
    locks: dict[str, asyncio.Lock] = {}          # one update at a time per chat
    albums: dict[tuple[str, str], dict] = {}     # files waiting for the rest of their album

    def who(update: Update) -> tuple[str, str | None, str | None]:
        u = update.effective_user
        return str(update.effective_chat.id), (u.full_name if u else None), (u.language_code if u else None)

    async def run(update: Update, fn, *args):
        chat_id = str(update.effective_chat.id)
        lock = locks.setdefault(chat_id, asyncio.Lock())
        started = time.monotonic()
        async with _typing(update.effective_chat), lock:
            outs = await asyncio.to_thread(fn, *args)
        await _send(update.effective_chat, outs)
        log.info("telegram: %s answered with %d message(s) in %.1fs", fn.__name__, len(outs), time.monotonic() - started)

    async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        chat, name, hint = who(update)
        await run(update, flow.start, chat, name, hint)

    async def new(update: Update, ctx):
        chat, _, hint = who(update)
        await run(update, flow.new, chat, hint)

    async def check(update: Update, ctx):
        chat, _, hint = who(update)
        await run(update, flow.check, chat, hint)

    async def menu(update: Update, ctx):
        chat, _, hint = who(update)
        await run(update, flow.menu, chat, hint)

    async def lang(update: Update, ctx):
        await _send(update.effective_chat, flow.pick_lang())

    async def help_(update: Update, ctx):
        chat, _, hint = who(update)
        await _send(update.effective_chat, flow.help(chat, hint))

    async def handle_files(update: Update, items: list[Incoming]):
        chat, name, hint = who(update)
        started = time.monotonic()
        await run(update, flow.files, chat, name, items, hint)
        log.info("telegram: %d file(s) answered in %.1fs", len(items), time.monotonic() - started)

    async def on_file(update: Update, ctx):
        msg = update.effective_message
        async with _typing(update.effective_chat):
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
        item = Incoming(filename, data, mime, msg.message_id)
        if not msg.media_group_id:
            await handle_files(update, [item])
            return
        # an album arrives as separate messages: wait for all of them, answer once
        key = (str(update.effective_chat.id), msg.media_group_id)
        entry = albums.setdefault(key, {"items": [], "task": None})
        entry["items"].append(item)
        if entry["task"]:
            entry["task"].cancel()

        async def flush():
            await asyncio.sleep(ALBUM_WAIT)
            done = albums.pop(key, None)
            if done:
                await handle_files(update, sorted(done["items"], key=lambda i: i.message_id or 0))
        entry["task"] = asyncio.create_task(flush())

    async def on_callback(update: Update, ctx):
        q = update.callback_query
        data = q.data or ""
        log.info("telegram: button pressed (%s)", data.split(":", 1)[0] or "?")
        with contextlib.suppress(Exception):
            await q.answer()

        async def drop_buttons():   # stop old buttons being pressed twice
            with contextlib.suppress(Exception):
                await q.edit_message_reply_markup(None)
        asyncio.create_task(drop_buttons())
        chat, name, hint = who(update)
        await run(update, flow.callback, chat, name, data, hint)

    async def on_text(update: Update, ctx):
        chat, _, hint = who(update)
        await run(update, flow.text, chat, hint, update.effective_message.text or "")

    async def on_contact(update: Update, ctx):
        chat, _, hint = who(update)
        contact = update.effective_message.contact
        own = bool(update.effective_user and contact.user_id == update.effective_user.id)
        await run(update, flow.phone, chat, hint, contact.phone_number or "", own)

    loop_holder = {}

    async def post_init(app_):
        loop_holder["loop"] = asyncio.get_running_loop()
        try:
            for code, cmds in COMMANDS.items():
                commands = [BotCommand(c, d) for c, d in cmds]
                if code == flow.langs[0]:
                    await app_.bot.set_my_commands(commands)
                await app_.bot.set_my_commands(commands, language_code=code)
        except Exception as exc:  # pragma: no cover - network
            log.warning("could not set the bot's command menu: %s", exc)

    async def on_error(update, ctx):
        kind = "button" if isinstance(update, Update) and update.callback_query else \
               "message" if isinstance(update, Update) and update.effective_message else "other"
        log.error("telegram: %s update failed: %r", kind, ctx.error, exc_info=ctx.error)
        if isinstance(update, Update) and update.effective_chat:
            with contextlib.suppress(Exception):
                chat, _, hint = who(update)
                lang = flow.lang(chat, hint)
                await update.effective_chat.send_message(flow.ui("error", lang))

    app = Application.builder().token(service.settings.telegram_token).concurrent_updates(True).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("menu", menu))
    app.add_handler(CommandHandler("new", new))
    app.add_handler(CommandHandler("check", check))
    app.add_handler(CommandHandler("lang", lang))
    app.add_handler(CommandHandler("help", help_))
    app.add_handler(MessageHandler(filters.Document.ALL | filters.PHOTO, on_file))
    app.add_handler(MessageHandler(filters.CONTACT, on_contact))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)

    def _deliver(chat_id: str, text: str, buttons=None):
        """Send from a dashboard thread through the bot's own event loop and wait for the result."""
        loop = loop_holder.get("loop")
        if not loop:
            raise RuntimeError("the bot is still starting")
        markup = _markup(Out("", buttons or [])) if buttons else None
        fut = asyncio.run_coroutine_threadsafe(
            app.bot.send_message(int(chat_id), text, parse_mode=ParseMode.HTML, reply_markup=markup), loop)
        fut.result(timeout=20)

    def notify_client(claim, status, text):
        chat_id = claim["contact"]
        lang = flow.lang(chat_id)
        if status == "needs_docs":
            # the claimant's next files go to this claim
            service.store.tg_set(chat_id, claim["id"])
            buttons = [[(flow.ui("btn_review", lang), "rv")]]
        else:
            buttons = [[(flow.ui("btn_menu", lang), "m:menu")]]
        _deliver(chat_id, text, buttons)

    service.client_notifiers["telegram"] = notify_client
    service.chat_senders["telegram"] = lambda chat_id, text: _deliver(chat_id, text)

    def notify_complete(claim):
        staff_chat = service.settings.telegram_staff_chat_id   # read each time: Settings may change it
        loop = loop_holder.get("loop")
        if not staff_chat or not loop or claim["channel"] == "telegram":   # Telegram claims reach staff on submit
            return
        text = f"✅ {claim['ref']}: all documents received ({claim['channel']}, {claim['contact_name'] or claim['contact']})."
        asyncio.run_coroutine_threadsafe(app.bot.send_message(staff_chat, text), loop)

    def notify_submit(claim):
        staff_chat = service.settings.telegram_staff_chat_id
        loop = loop_holder.get("loop")
        if not staff_chat or not loop:
            return
        text = f"{claim['ref']}: claim submitted for review (policy {claim['policy_no'] or '—'}, {claim['contact_name'] or claim['contact']})."
        asyncio.run_coroutine_threadsafe(app.bot.send_message(staff_chat, text), loop)

    # tagged so a restart with a new token can take this bot's callbacks off again
    notify_complete._telegram = notify_submit._telegram = True
    service.on_complete.append(notify_complete)
    service.on_submit.append(notify_submit)
    return app


def detach(service: ClaimsService) -> None:
    """Remove a stopped bot's hooks from the service."""
    service.client_notifiers.pop("telegram", None)
    service.chat_senders.pop("telegram", None)
    service.on_complete[:] = [cb for cb in service.on_complete if not getattr(cb, "_telegram", False)]
    service.on_submit[:] = [cb for cb in service.on_submit if not getattr(cb, "_telegram", False)]
