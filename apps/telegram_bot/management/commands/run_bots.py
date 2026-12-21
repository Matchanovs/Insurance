import asyncio

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.telegram_bot.runner import run_all


class Command(BaseCommand):
    help = "Hamma faol Telegram botlarni ishga tushiradi (long polling)"

    def handle(self, **options):
        if settings.TELEGRAM_MODE == "webhook":
            self.stdout.write("TELEGRAM_MODE=webhook: polling kerak emas.")
            return
        try:
            asyncio.run(run_all())
        except KeyboardInterrupt:
            pass
