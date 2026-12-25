"""Settings changed on the dashboard (admin only), on top of the Railway variables.

A value saved here wins over the environment variable; "reset" removes it and the
Railway value applies again. Secrets (bot token, AI key, mailbox passwords) are kept
encrypted with SETTINGS_KEY and are never shown in full or written to the logs.

Changes apply at once: the values are written into the running service's Settings
object, the AI reader is rebuilt, and the Telegram bot restarts when its token changes.
"""
from __future__ import annotations

import copy
import json
import logging
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser

from .ai import PROVIDERS
from .mailbox import Mailbox
from .products import for_channel
from .secretbox import SecretBox, mask

log = logging.getLogger(__name__)

TOKEN_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{30,}$")
CHAT_RE = re.compile(r"^(-?\d{3,20}|@[A-Za-z][A-Za-z0-9_]{3,31})$")
PREFIX_RE = re.compile(r"^[A-Z0-9]{2,6}$")
URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:\d+)?(/[A-Za-z0-9._~/-]*)?$")
PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")
TG_TAGS = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "code", "pre", "a", "blockquote", "tg-spoiler"}


@dataclass
class Field:
    key: str            # attribute of config.Settings
    section: str
    label: str
    kind: str = "text"  # text, int, bool, choice, secret
    help: str = ""
    lo: int = 0
    hi: int = 0


FIELDS = [
    Field("company_name", "general", "Kompaniya nomi", help="Bot xabarlarida, email javoblarida va sarlavhalarda ko'rinadi."),
    Field("review_days", "general", "Ko'rib chiqish muddati, kun", "int",
          "Qabul qilingan arizani shu kun ichida ko'rib chiqish kerak.", 1, 90),
    Field("reply_language", "general", "Email javoblari tili", "choice"),
    Field("email_auto_reply", "general", "Email javoblarini avtomatik yuborish", "bool",
          "O'chiq bo'lsa, javoblar «Chiquvchi xatlar»da kutadi va xodim tugma bilan yuboradi."),
    Field("max_file_mb", "general", "Fayl hajmi chegarasi, MB", "int", "Bundan katta fayllar qabul qilinmaydi.", 1, 50),
    Field("email_poll_seconds", "general", "Pochtani tekshirish oralig'i, soniya", "int", "", 15, 3600),
    Field("telegram_token", "telegram", "Bot tokeni", "secret",
          "@BotFather bergan token. Saqlangach bot shu token bilan qayta ishga tushadi."),
    Field("telegram_staff_chat_id", "telegram", "Xodimlar guruhi (chat ID)",
          help="Yangi arizalar haqida xabar shu chatga boradi. Masalan: -1001234567890. Bo'sh bo'lsa xabar yuborilmaydi."),
    Field("telegram_product", "telegram", "Bot qabul qiladigan hujjatlar ro'yxati", "choice",
          "Menyu o'chiq bo'lsa bot shu ro'yxatdan foydalanadi."),
    Field("telegram_menu", "telegram", "Bot menyusidagi sug'urta turlari",
          help="Mijoz polis raqamidan oldin shu turlardan birini tanlaydi. Ro'yxat nomlari vergul bilan, "
               "masalan: apex_claim,international. Ikkitadan kam bo'lsa menyu chiqmaydi."),
    Field("telegram_ref_prefix", "telegram", "Ariza raqami prefiksi",
          help="Yangi arizalar raqami shu bilan boshlanadi, masalan APX-20261217-1234. 2-6 ta lotin harfi yoki raqam."),
    Field("ai_provider", "ai", "AI xizmati", "choice"),
    Field("ai_api_key", "ai", "API kaliti", "secret", "Xizmat saytidan olingan kalit."),
    Field("ai_model", "ai", "Model", help="Bo'sh qolsa xizmatning standart modeli ishlatiladi (bor bo'lsa)."),
    Field("ai_base_url", "ai", "API manzili (base URL)",
          help="Faqat «Boshqa» xizmat uchun yoki o'z serveringiz uchun. Masalan: https://api.example.com/v1"),
]
BY_KEY = {f.key: f for f in FIELDS}
SECTIONS = {"general": "Umumiy", "telegram": "Telegram bot", "ai": "AI", "email": "Email", "texts": "Bot matnlari"}
LANG_CHOICES = [("uz+ru", "O'zbek va rus"), ("uz", "O'zbek"), ("ru", "Rus"), ("en", "Ingliz"), ("uz+ru+en", "O'zbek, rus va ingliz")]


class _TagCheck(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.bad = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in TG_TAGS:
            self.bad.append(tag)
        else:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            self.bad.append("/" + tag)


def check_bot_text(new: str, default: str) -> str | None:
    """Why a custom bot text can't be used, or None when it is fine."""
    if not new.strip():
        return "Matn bo'sh"
    if len(new) > 3500:
        return "Matn juda uzun (3500 belgidan oshmasin)"
    extra = set(PLACEHOLDER_RE.findall(new)) - set(PLACEHOLDER_RE.findall(default))
    if extra:
        return "Bu matnda bunday qiymat yo'q: " + ", ".join("{" + x + "}" for x in sorted(extra))
    try:
        new.format(**{k: "x" for k in PLACEHOLDER_RE.findall(default)})
    except (KeyError, IndexError, ValueError):
        return "Figurali qavslar { } noto'g'ri ishlatilgan"
    p = _TagCheck()
    p.feed(new)
    p.close()
    if p.bad or p.stack:
        return "HTML teglar noto'g'ri: faqat <b>, <i>, <u>, <s>, <code> va yopilgan teglar mumkin"
    return None


class AdminSettings:
    def __init__(self, service, box: SecretBox | None = None):
        self.svc = service
        self.store = service.store
        self.box = box or SecretBox()
        self.base = copy.copy(service.settings)     # Railway values, the fallback
        self.problems: list[str] = []               # e.g. a secret that can't be decrypted
        self.apply()

    # ---- reading -------------------------------------------------------------
    def _rows(self):
        return self.store.settings_rows()

    def _value(self, row) -> str | None:
        if row["secret"]:
            return self.box.open(row["value"])
        return row["value"]

    def _convert(self, f: Field, raw: str):
        if f.kind == "int":
            return int(raw)
        if f.kind == "bool":
            return raw == "1"
        return raw

    def apply(self) -> None:
        """Write the effective values into the running Settings and rebuild what depends on them."""
        s, rows, problems = self.svc.settings, self._rows(), []
        for f in FIELDS:
            value = getattr(self.base, f.key)
            row = rows.get(f.key)
            if row is not None:
                plain = self._value(row)
                if plain is None:
                    problems.append(f"«{f.label}» ochilmadi (SETTINGS_KEY o'zgargan?), Railway qiymati ishlatilmoqda")
                else:
                    try:
                        value = self._convert(f, plain)
                    except ValueError:
                        pass
            setattr(s, f.key, value)
        self.svc.mailboxes = self.mailboxes(rows, problems)
        self.svc.text_overrides = {
            tuple(k.split(":", 2)[1:]): r["value"] for k, r in rows.items() if k.startswith("bot_text:")}
        self.problems = problems
        self.svc.reload_ai()

    def source(self, key: str) -> str:
        """'panel' when saved on the dashboard, 'railway' when only the variable is set, else ''."""
        if key in self._rows():
            return "panel"
        return "railway" if getattr(self.base, key) not in ("", None) else ""

    def view(self, section: str) -> list[dict]:
        out = []
        for f in FIELDS:
            if f.section != section:
                continue
            value = getattr(self.svc.settings, f.key)
            item = {"f": f, "source": self.source(f.key), "value": value, "choices": self.choices(f)}
            if f.kind == "secret":
                item["value"] = mask(value)
                item["is_set"] = bool(value)
            out.append(item)
        return out

    def choices(self, f: Field) -> list[tuple[str, str]]:
        if f.key == "reply_language":
            return LANG_CHOICES
        if f.key == "telegram_product":
            return [(pid, p.name("uz")) for pid, p in for_channel(self.svc.products, "telegram").items()]
        if f.key == "ai_provider":
            return [(k, v["label"]) for k, v in PROVIDERS.items()]
        return []

    # ---- saving --------------------------------------------------------------
    def save(self, section: str, form: dict) -> tuple[list[str], set[str]]:
        """Save one section's form. Returns (errors, keys that changed). Nothing is saved when there are errors."""
        errors, puts, clears = [], {}, []
        s = self.svc.settings
        for f in FIELDS:
            if f.section != section:
                continue
            raw = form.get(f.key)
            if f.kind == "secret":
                if form.get(f.key + "__clear"):
                    clears.append(f.key)
                    continue
                raw = (raw or "").strip()
                if not raw:
                    continue                     # an empty secret box keeps what is saved
                err = self._check(f, raw)
                if err:
                    errors.append(err)
                elif not self.box.ready:
                    errors.append("Maxfiy qiymatlarni saqlash uchun Railway'da SETTINGS_KEY o'rnatilmagan")
                else:
                    puts[f.key] = raw
                continue
            if f.kind == "bool":
                raw = "1" if raw else "0"
            raw = (raw or "").strip()
            if f.key == "telegram_ref_prefix":
                raw = raw.upper()
            err = self._check(f, raw)
            if err:
                errors.append(err)
                continue
            current = getattr(s, f.key)
            current = ("1" if current else "0") if f.kind == "bool" else str(current if current is not None else "")
            if raw != current:
                puts[f.key] = raw
        if section == "ai":
            provider = puts.get("ai_provider", s.ai_provider)
            base_url = puts.get("ai_base_url", s.ai_base_url)
            if provider == "custom" and not base_url:
                errors.append("«Boshqa» xizmat uchun API manzilini kiriting")
            model = puts.get("ai_model", s.ai_model)
            if not model and not PROVIDERS.get(provider, {}).get("model"):
                errors.append(f"{PROVIDERS.get(provider, PROVIDERS['custom'])['label']} uchun modelni kiriting")
        if errors:
            return errors, set()
        for key, raw in puts.items():
            secret = BY_KEY[key].kind == "secret"
            self.store.setting_put(key, self.box.seal(raw) if secret else raw, secret=secret)
        for key in clears:
            # an empty value saved on the panel switches it off even if Railway has one
            self.store.setting_put(key, self.box.seal("") if self.box.ready else "", secret=self.box.ready)
        changed = set(puts) | set(clears)
        if changed:
            self.apply()
            log.info("settings changed on the dashboard: %s", ", ".join(sorted(changed)))
        return [], changed

    def reset(self, key: str) -> bool:
        if key not in BY_KEY:
            return False
        self.store.setting_delete(key)
        self.apply()
        log.info("setting reset to the Railway value: %s", key)
        return True

    def _check(self, f: Field, raw: str) -> str | None:
        if f.kind == "int":
            try:
                n = int(raw)
            except ValueError:
                return f"«{f.label}» raqam bo'lishi kerak"
            if not f.lo <= n <= f.hi:
                return f"«{f.label}» {f.lo} dan {f.hi} gacha bo'lishi kerak"
        if f.kind == "choice" and raw not in {c for c, _ in self.choices(f)}:
            return f"«{f.label}»: ro'yxatdan tanlang"
        if f.key == "company_name" and not 2 <= len(raw) <= 80:
            return "Kompaniya nomi 2 dan 80 belgigacha bo'lsin"
        if f.key == "telegram_token" and not TOKEN_RE.match(raw):
            return "Bot tokeni noto'g'ri ko'rinishda (masalan 123456789:AAE...)"
        if f.key == "telegram_staff_chat_id" and raw and not CHAT_RE.match(raw):
            return "Chat ID raqam (masalan -1001234567890) yoki @kanal_nomi bo'lishi kerak"
        if f.key == "telegram_ref_prefix" and not PREFIX_RE.match(raw):
            return "Prefiks 2-6 ta lotin harfi yoki raqam bo'lsin"
        if f.key == "telegram_menu" and raw:
            unknown = [x.strip() for x in raw.split(",") if x.strip() and x.strip() not in self.svc.products]
            if unknown:
                return "Bunday hujjatlar ro'yxati yo'q: " + ", ".join(unknown)
        if f.key == "ai_api_key" and (len(raw) < 8 or len(raw) > 400 or any(c.isspace() for c in raw)):
            return "API kaliti noto'g'ri ko'rinishda"
        if f.key == "ai_model" and raw and not re.fullmatch(r"[A-Za-z0-9._:/@-]{1,120}", raw):
            return "Model nomida faqat harf, raqam va . _ - : / belgilari bo'lsin"
        if f.key == "ai_base_url" and raw and not URL_RE.match(raw):
            return "API manzili https:// bilan boshlansin"
        return None

    # ---- mailboxes -----------------------------------------------------------
    def mailboxes(self, rows=None, problems: list | None = None) -> list[Mailbox]:
        rows = self._rows() if rows is None else rows
        row = rows.get("mailboxes")
        if row is None:
            return []
        plain = self._value(row)
        if plain is None:
            if problems is not None:
                problems.append("Pochta qutilari ochilmadi (SETTINGS_KEY o'zgargan?)")
            return []
        try:
            return [Mailbox.from_dict(d) for d in json.loads(plain)]
        except (ValueError, TypeError):
            return []

    def save_mailboxes(self, boxes: list[Mailbox]) -> None:
        if not self.box.ready:
            raise RuntimeError("Maxfiy qiymatlarni saqlash uchun Railway'da SETTINGS_KEY o'rnatilmagan")
        data = json.dumps([b.to_dict() for b in boxes], ensure_ascii=False)
        self.store.setting_put("mailboxes", self.box.seal(data), secret=True)
        self.apply()

    # ---- bot texts -----------------------------------------------------------
    def save_text(self, key: str, lang: str, value: str, default: str) -> str | None:
        value = value.replace("\r\n", "\n").strip()
        if value == default.strip():
            self.store.setting_delete(f"bot_text:{key}:{lang}")
            self.apply()
            return None
        err = check_bot_text(value, default)
        if err:
            return err
        self.store.setting_put(f"bot_text:{key}:{lang}", value)
        self.apply()
        return None

    def reset_text(self, key: str, lang: str) -> None:
        self.store.setting_delete(f"bot_text:{key}:{lang}")
        self.apply()


def telegram_get_me(token: str) -> str:  # pragma: no cover - network
    """The bot's @username, or raises RuntimeError with an Uzbek message (the token is never included)."""
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getMe", timeout=15) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise RuntimeError("Telegram tokenni qabul qilmadi" if exc.code in (401, 404) else f"Telegram xatosi {exc.code}") from None
    except Exception:
        raise RuntimeError("Telegram'ga ulanib bo'lmadi") from None
    if not data.get("ok"):
        raise RuntimeError("Telegram tokenni qabul qilmadi")
    return "@" + (data.get("result", {}).get("username") or "?")
