import asyncio

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.telegram_bot.runner import ALIVE, run_all


async def idle():
    while True:
        ALIVE.touch()
        await asyncio.sleep(30)


class Command(BaseCommand):
    help = "Hamma faol Telegram botlarni ishga tushiradi (long polling)"

    def handle(self, **options):
        if settings.TELEGRAM_MODE == "webhook":
            self.stdout.write("TELEGRAM_MODE=webhook: polling kerak emas.")
        try:
            asyncio.run(idle() if settings.TELEGRAM_MODE == "webhook" else run_all())
        except KeyboardInterrupt:
            pass
