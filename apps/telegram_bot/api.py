"""Small synchronous Telegram client for the web and worker processes (the bot itself uses aiogram)."""
import http.client
import json
import urllib.error
import urllib.request

from django.conf import settings


class TelegramError(Exception):
    """`permanent` errors (blocked bot, wrong token) are not worth retrying."""

    def __init__(self, text, permanent=False):
        super().__init__(text)
        self.permanent = permanent


def call(token: str, method: str, **params):
    request = urllib.request.Request(  # noqa: S310 (fixed https address from settings)
        f"{settings.TELEGRAM_API}/bot{token}/{method}", data=json.dumps(params).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
            return json.load(response)["result"]
    except urllib.error.HTTPError as exc:
        # `from None`: the original error holds the address, which contains the token
        text = {401: "Token noto'g'ri", 404: "Token noto'g'ri", 403: "Foydalanuvchi botni to'xtatgan"}.get(
            exc.code, f"Telegram xatosi {exc.code}")
        raise TelegramError(text, permanent=exc.code in (400, 401, 403, 404)) from None
    except (OSError, http.client.HTTPException, ValueError, KeyError):
        raise TelegramError("Telegram bilan bog'lanib bo'lmadi") from None
