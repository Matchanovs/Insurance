"""Settings, all read from environment variables (Railway "Variables" tab).

See .env.example for the full list with explanations.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


@dataclass
class Settings:
    company_name: str = "ClaimsOS"
    data_dir: Path = Path("./data")
    products_dir: Path = Path(__file__).resolve().parent.parent / "config" / "products"
    reply_language: str = "uz+ru"
    # Safety switch: while false, email replies are saved in the dashboard
    # outbox and NOT sent. Staff can send them one by one from the dashboard.
    email_auto_reply: bool = False
    max_file_mb: int = 20

    # Staff dashboard
    port: int = 8000
    admin_user: str = "admin"
    admin_password: str = ""

    # Email (IMAP in, SMTP out)
    imap_host: str = ""
    imap_port: int = 993
    imap_user: str = ""
    imap_password: str = ""
    imap_folder: str = "INBOX"
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = False
    email_from: str = ""
    email_poll_seconds: int = 60
    # Only emails that arrived after this date are processed (DD-Mon-YYYY, IMAP format)
    email_since: str = ""

    # AI document recognition (off when there is no key). Any provider in ai.PROVIDERS;
    # GEMINI_API_KEY alone still works and means provider "gemini".
    ai_provider: str = "gemini"
    ai_api_key: str = ""
    ai_model: str = ""
    ai_base_url: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-flash-latest"

    # Telegram
    telegram_token: str = ""
    telegram_staff_chat_id: str = ""
    telegram_product: str = "apex_claim"   # the checklist the bot uses when there is no menu
    telegram_menu: str = ""                # products the bot offers in a menu, comma separated; empty = no menu
    telegram_ref_prefix: str = "APX"       # claim numbers look like APX-20261216-1234

    # Dashboard
    review_days: int = 10                  # an accepted claim should be decided within this many days
    tz_offset_hours: int = 5               # times on the dashboard (Uzbekistan, UTC+5, no DST)

    extra: dict = field(default_factory=dict)

    @property
    def email_enabled(self) -> bool:
        return bool(self.imap_host and self.imap_user and self.imap_password)

    def ai_config(self) -> tuple[str, str, str, str]:
        """(provider, api key, model, base url) for document recognition."""
        if self.ai_api_key:
            return self.ai_provider or "gemini", self.ai_api_key, self.ai_model, self.ai_base_url
        if self.gemini_api_key and (self.ai_provider or "gemini") == "gemini":
            return "gemini", self.gemini_api_key, self.ai_model or self.gemini_model, ""
        return self.ai_provider or "gemini", "", self.ai_model, self.ai_base_url

    @property
    def ai_enabled(self) -> bool:
        return bool(self.ai_config()[1])

    @property
    def gemini_enabled(self) -> bool:
        return self.ai_enabled

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_token)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "claimsos.db"

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"

    @property
    def templates_dir(self) -> Path:
        """Forms sent to claimants (e.g. the application template); uploaded on the dashboard."""
        return Path(self.extra.get("templates_dir") or self.data_dir / "templates")


def load_settings() -> Settings:
    e = os.environ.get
    s = Settings(
        company_name=e("COMPANY_NAME", "ClaimsOS"),
        data_dir=Path(e("DATA_DIR", "./data")),
        reply_language=e("REPLY_LANGUAGE", "uz+ru"),
        email_auto_reply=_bool("EMAIL_AUTO_REPLY", False),
        max_file_mb=_int("MAX_FILE_MB", 20),
        port=_int("PORT", 8000),
        admin_user=e("ADMIN_USER", "admin"),
        admin_password=e("ADMIN_PASSWORD", ""),
        imap_host=e("IMAP_HOST", ""),
        imap_port=_int("IMAP_PORT", 993),
        imap_user=e("IMAP_USER", ""),
        imap_password=e("IMAP_PASSWORD", ""),
        imap_folder=e("IMAP_FOLDER", "INBOX"),
        smtp_host=e("SMTP_HOST", ""),
        smtp_port=_int("SMTP_PORT", 465),
        smtp_user=e("SMTP_USER", "") or e("IMAP_USER", ""),
        smtp_password=e("SMTP_PASSWORD", "") or e("IMAP_PASSWORD", ""),
        smtp_starttls=_bool("SMTP_STARTTLS", False),
        email_from=e("EMAIL_FROM", "") or e("IMAP_USER", ""),
        email_poll_seconds=_int("EMAIL_POLL_SECONDS", 60),
        email_since=e("EMAIL_SINCE", ""),
        ai_provider=(e("AI_PROVIDER", "") or "gemini").strip().lower(),
        ai_api_key=e("AI_API_KEY", ""),
        ai_model=e("AI_MODEL", ""),
        ai_base_url=e("AI_BASE_URL", ""),
        gemini_api_key=e("GEMINI_API_KEY", ""),
        gemini_model=e("GEMINI_MODEL", "") or "gemini-flash-latest",
        telegram_token=e("TELEGRAM_BOT_TOKEN", ""),
        telegram_staff_chat_id=e("TELEGRAM_STAFF_CHAT_ID", ""),
        telegram_product=e("TELEGRAM_PRODUCT", "") or "apex_claim",
        telegram_menu=e("TELEGRAM_MENU", "apex_claim,international"),
        telegram_ref_prefix=(e("TELEGRAM_REF_PREFIX", "") or "APX").strip().upper(),
        review_days=_int("REVIEW_DAYS", 10),
        tz_offset_hours=_int("TZ_OFFSET_HOURS", 5),
    )
    if e("TEMPLATES_DIR"):
        s.extra["templates_dir"] = e("TEMPLATES_DIR")
    if e("PRODUCTS_DIR"):
        s.products_dir = Path(e("PRODUCTS_DIR"))
    return s
