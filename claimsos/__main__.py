"""Start ClaimsOS.

    python -m claimsos run                       # dashboard + email + Telegram
    python -m claimsos check --product vmi FILE  # check files on the command line
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import mimetypes
import sys
import tempfile
from pathlib import Path

from .config import load_settings

log = logging.getLogger("claimsos")


async def _email_loop(channel) -> None:
    """Read every mailbox that can receive; mailboxes added in Settings are picked up on the next round."""
    while True:
        try:
            if any(b.can_receive for b in channel.boxes()):
                n = await asyncio.to_thread(channel.poll_once)
                if n:
                    log.info("processed %d new email(s)", n)
        except Exception as exc:
            log.warning("email poll failed: %s", exc.__class__.__name__)
        await asyncio.sleep(max(15, channel.s.email_poll_seconds))


class TelegramRunner:
    """Starts the bot, and restarts it when the token is changed on the Settings page."""

    def __init__(self, service):
        self.svc = service
        self.app = None
        self.lock = asyncio.Lock()
        self.error = ""

    async def start(self) -> None:
        if not self.svc.settings.telegram_token:
            return
        from telegram import Update
        from .channels.telegram_bot import build_application
        app = build_application(self.svc)
        try:
            await app.initialize()
            if app.post_init:
                await app.post_init(app)
            await app.start()
            with contextlib.suppress(Exception):
                info = await app.bot.get_webhook_info()
                log.info("telegram: webhook %s, pending updates %d, allowed before start: %s",
                         "set" if info.url else "none", info.pending_update_count,
                         ",".join(info.allowed_updates or []) or "all")
            # Ask for every update type. Without this Telegram keeps whatever list the
            # token was last given, which can leave out button presses (callback_query).
            await app.updater.start_polling(drop_pending_updates=False, allowed_updates=Update.ALL_TYPES)
        except Exception as exc:
            from .channels.telegram_bot import detach
            detach(self.svc)
            self.error = "bot ishga tushmadi (token noto'g'ri bo'lishi mumkin)"
            log.warning("telegram: could not start: %s", exc.__class__.__name__)
            with contextlib.suppress(Exception):
                await app.shutdown()
            return
        self.app, self.error = app, ""
        log.info("telegram: bot started")

    async def stop(self) -> None:
        app, self.app = self.app, None
        if app is None:
            return
        from .channels.telegram_bot import detach
        detach(self.svc)
        with contextlib.suppress(Exception):
            await app.updater.stop()
        with contextlib.suppress(Exception):
            await app.stop()
        with contextlib.suppress(Exception):
            await app.shutdown()
        log.info("telegram: bot stopped")

    async def restart(self) -> None:
        async with self.lock:
            await self.stop()
            await self.start()

    @property
    def running(self) -> bool:
        return self.app is not None


async def _run() -> None:
    import uvicorn

    from .channels.email_channel import EmailChannel
    from .service import ClaimsService
    from .web.app import create_app

    settings = load_settings()
    service = ClaimsService(settings)
    email_channel = EmailChannel(service)
    telegram = TelegramRunner(service)
    service.restart_telegram = telegram.restart
    service.telegram_runner = telegram
    app = create_app(service, email_channel)   # applies the values saved on the Settings page
    log.info("products: %s", ", ".join(service.products))
    from .maintenance import run as housekeeping
    housekeeping(service.store)
    log.info("email: %d mailbox(es) (auto-reply %s), telegram: %s",
             sum(1 for b in email_channel.boxes() if b.can_receive),
             "ON" if settings.email_auto_reply else "off (outbox only)",
             "on" if settings.telegram_enabled else "off")

    tasks = []
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=settings.port, log_level="info"))
    tasks.append(asyncio.create_task(server.serve()))
    tasks.append(asyncio.create_task(_email_loop(email_channel)))
    await telegram.start()
    try:
        await tasks[0]
    finally:
        for t in tasks[1:]:
            t.cancel()
        await telegram.stop()


def _check(args) -> int:
    from .checker import check_claim, FileInfo
    from .classify import classify
    from .extract import extract
    from .products import load_products
    from .replies import build_reply

    settings = load_settings()
    products = load_products(settings.products_dir)
    product = products.get(args.product)
    if product is None:
        print(f"Unknown product. Choose one of: {', '.join(products)}")
        return 2
    infos = []
    for i, name in enumerate(args.files, 1):
        p = Path(name)
        data = p.read_bytes()
        ex = extract(data, p.name, mimetypes.guess_type(p.name)[0])
        types = classify(product, p.name, ex.text)
        print(f"{p.name}: {', '.join(types) or 'not recognised'} {('· ' + ', '.join(ex.problems)) if ex.problems else ''}")
        infos.append(FileInfo(i, p.name, types, ex.problems))
    answers = {q: None for q in product.questions}
    for a in args.yes or []:
        answers[a] = True
    for a in args.no or []:
        answers[a] = False
    result = check_claim(product, infos, answers)
    print()
    print(build_reply("CLM-TEST", product, result, args.lang or settings.reply_language, "email"))
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stdout)
    # httpx logs every request URL, and Telegram's URLs contain the bot token.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(prog="claimsos")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="start dashboard, email and Telegram")
    c = sub.add_parser("check", help="check files against a product checklist")
    c.add_argument("--product", required=True)
    c.add_argument("--lang")
    c.add_argument("--yes", action="append", help="question id answered yes (e.g. medicines)")
    c.add_argument("--no", action="append", help="question id answered no")
    c.add_argument("files", nargs="+")
    args = parser.parse_args(argv)
    if args.cmd == "run":
        asyncio.run(_run())
        return 0
    return _check(args)


if __name__ == "__main__":
    sys.exit(main())
