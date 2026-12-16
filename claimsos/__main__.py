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


async def _email_loop(channel, seconds: int) -> None:
    while True:
        try:
            n = await asyncio.to_thread(channel.poll_once)
            if n:
                log.info("processed %d new email(s)", n)
        except Exception as exc:
            log.warning("email poll failed: %s", exc)
        await asyncio.sleep(max(15, seconds))


async def _run() -> None:
    import uvicorn

    from .channels.email_channel import EmailChannel
    from .service import ClaimsService
    from .web.app import create_app

    settings = load_settings()
    service = ClaimsService(settings)
    email_channel = EmailChannel(service)
    app = create_app(service, email_channel)
    log.info("products: %s", ", ".join(service.products))
    from .maintenance import run as housekeeping
    housekeeping(service.store)
    log.info("email: %s (auto-reply %s), telegram: %s",
             "on" if settings.email_enabled else "off",
             "ON" if settings.email_auto_reply else "off (outbox only)",
             "on" if settings.telegram_enabled else "off")

    tasks = []
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=settings.port, log_level="info"))
    tasks.append(asyncio.create_task(server.serve()))
    if settings.email_enabled:
        tasks.append(asyncio.create_task(_email_loop(email_channel, settings.email_poll_seconds)))

    tg_app = None
    if settings.telegram_enabled:
        from .channels.telegram_bot import build_application
        tg_app = build_application(service)
        await tg_app.initialize()
        if tg_app.post_init:
            await tg_app.post_init(tg_app)
        await tg_app.start()
        from telegram import Update
        with contextlib.suppress(Exception):
            info = await tg_app.bot.get_webhook_info()
            log.info("telegram: webhook %s, pending updates %d, allowed before start: %s",
                     "set" if info.url else "none", info.pending_update_count,
                     ",".join(info.allowed_updates or []) or "all")
        # Ask for every update type. Without this Telegram keeps whatever list the
        # token was last given, which can leave out button presses (callback_query).
        await tg_app.updater.start_polling(drop_pending_updates=False, allowed_updates=Update.ALL_TYPES)
    try:
        await tasks[0]
    finally:
        for t in tasks[1:]:
            t.cancel()
        if tg_app:
            await tg_app.updater.stop()
            await tg_app.stop()
            await tg_app.shutdown()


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
