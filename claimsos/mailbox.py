"""The company's mailboxes that claims arrive on (IMAP in, SMTP out).

One may come from the environment variables (IMAP_HOST, ...); the rest are added
on the dashboard's Settings page: a Gmail address (with an app password) or a
mailbox on the company's own domain (any IMAP/SMTP server).
"""
from __future__ import annotations

import re
import secrets
from dataclasses import asdict, dataclass

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
HOST_RE = re.compile(r"^[A-Za-z0-9.-]+$")

GMAIL = {"imap_host": "imap.gmail.com", "imap_port": 993, "smtp_host": "smtp.gmail.com",
         "smtp_port": 465, "smtp_starttls": False}


@dataclass
class Mailbox:
    id: str
    address: str
    password: str = ""
    kind: str = "domain"          # "gmail" or "domain"
    label: str = ""
    user: str = ""                # login name, when it differs from the address
    imap_host: str = ""
    imap_port: int = 993
    imap_folder: str = "INBOX"
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_starttls: bool = False
    enabled: bool = True
    since: str = ""               # first run reads mail from this date (DD-Mon-YYYY), else today
    from_env: bool = False        # set by Railway variables, read-only on the dashboard
    smtp_user: str = ""           # only the Railway mailbox may log in to SMTP differently
    smtp_password: str = ""

    @property
    def login(self) -> str:
        return self.user or self.address

    @property
    def can_receive(self) -> bool:
        return bool(self.enabled and self.imap_host and self.login and self.password)

    @property
    def smtp_login(self) -> tuple[str, str]:
        return (self.smtp_user or self.login), (self.smtp_password or self.password)

    @property
    def can_send(self) -> bool:
        return bool(self.enabled and self.smtp_host and all(self.smtp_login))

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("from_env", "smtp_user", "smtp_password"):
            d.pop(k)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Mailbox":
        skip = ("from_env", "smtp_user", "smtp_password")
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d and k not in skip})


def new_id() -> str:
    return "mb" + secrets.token_hex(3)


def env_mailbox(settings) -> Mailbox | None:
    """The mailbox set with Railway variables, if any."""
    if not (settings.imap_host or settings.smtp_host):
        return None
    return Mailbox(
        id="env", address=(settings.email_from or settings.imap_user or settings.smtp_user).lower(),
        password=settings.imap_password,
        kind="domain", label="Railway o'zgaruvchilari", user=settings.imap_user,
        imap_host=settings.imap_host, imap_port=settings.imap_port, imap_folder=settings.imap_folder or "INBOX",
        smtp_host=settings.smtp_host, smtp_port=settings.smtp_port, smtp_starttls=settings.smtp_starttls,
        since=settings.email_since, from_env=True,
        smtp_user=settings.smtp_user, smtp_password=settings.smtp_password,
    )


def _port(value, default: int) -> int:
    try:
        n = int(str(value if value is not None else "").strip() or default)
    except ValueError:
        raise ValueError("Port raqam bo'lishi kerak")
    if not 1 <= n <= 65535:
        raise ValueError("Port 1 dan 65535 gacha bo'lishi kerak")
    return n


def from_form(form: dict, old: Mailbox | None = None) -> Mailbox:
    """Build a mailbox from the Settings form. Raises ValueError with an Uzbek message."""
    address = (form.get("address") or "").strip().lower()
    if not EMAIL_RE.match(address):
        raise ValueError("Email manzili noto'g'ri")
    kind = "gmail" if form.get("kind") == "gmail" else "domain"
    password = (form.get("password") or "").replace(" ", "" if kind == "gmail" else " ").strip()
    if not password and old is not None:
        password = old.password          # an empty password box keeps the saved one
    if not password:
        raise ValueError("Parolni kiriting" + (" (Gmail uchun ilova paroli)" if kind == "gmail" else ""))
    box = Mailbox(id=old.id if old else new_id(), address=address, password=password, kind=kind,
                  label=(form.get("label") or "").strip()[:60], enabled=bool(form.get("enabled")),
                  since=(old.since if old else ""))
    if kind == "gmail":
        # Gmail and Google Workspace addresses (also on a company domain) use Google's servers
        box.imap_host, box.imap_port = GMAIL["imap_host"], GMAIL["imap_port"]
        box.smtp_host, box.smtp_port, box.smtp_starttls = GMAIL["smtp_host"], GMAIL["smtp_port"], False
        return box
    box.user = (form.get("user") or "").strip()
    box.imap_host = (form.get("imap_host") or "").strip().lower()
    box.smtp_host = (form.get("smtp_host") or "").strip().lower()
    for host in (box.imap_host, box.smtp_host):
        if not host or not HOST_RE.match(host):
            raise ValueError("IMAP va SMTP server manzillarini kiriting (masalan mail.kompaniya.uz)")
    box.imap_port = _port(form.get("imap_port"), 993)
    box.smtp_port = _port(form.get("smtp_port"), 465)
    box.smtp_starttls = form.get("smtp_security") == "starttls"
    box.imap_folder = (form.get("imap_folder") or "INBOX").strip()[:100] or "INBOX"
    return box
