"""Reading a mailbox over IMAP without changing anything in it, and taking messages apart."""
import email
import email.utils
import hashlib
import imaplib
import ipaddress
import re
import socket
import ssl
from datetime import timedelta
from email.message import EmailMessage
from email.policy import default as policy

from django.conf import settings
from django.utils import timezone

TIMEOUT = 30
MIN_INLINE_IMAGE = 8 * 1024  # smaller inline pictures are logos in signatures
CODE = re.compile(r"\bK-\d{4}-\d{4,6}\b", re.I)


class MailboxError(Exception):
    """Text for the administrator."""


def _check_host(box):
    """On a shared server an administrator must not be able to reach our internal services through this form."""
    if settings.ALLOW_PRIVATE_MAIL_HOSTS:
        return
    try:
        addresses = {ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(box.imap_host, box.port)}
    except (OSError, UnicodeError) as exc:
        raise MailboxError("Server manzili topilmadi.") from exc
    if any(not a.is_global for a in addresses):
        raise MailboxError("Bu manzil ichki tarmoqqa tegishli, unga ulanib bo'lmaydi.")


def connect(box):
    _check_host(box)
    try:
        if box.use_ssl:
            imap = imaplib.IMAP4_SSL(box.imap_host, box.port, ssl_context=ssl.create_default_context(), timeout=TIMEOUT)
        else:
            imap = imaplib.IMAP4(box.imap_host, box.port, timeout=TIMEOUT)
    except ssl.SSLError as exc:
        raise MailboxError("SSL sertifikat xatosi. Port va SSL sozlamasini tekshiring.") from exc
    except (OSError, imaplib.IMAP4.error) as exc:
        raise MailboxError("Serverga ulanib bo'lmadi. Manzil va portni tekshiring.") from exc
    try:
        imap.login(box.username, box.password)
    except (imaplib.IMAP4.error, UnicodeEncodeError) as exc:
        _close(imap)
        raise MailboxError("Login yoki parol qabul qilinmadi. Gmail uchun «App password» kerak.") from exc
    folder = '"' + box.folder.replace("\\", "").replace('"', "") + '"'
    typ, _ = imap.select(folder, readonly=True)
    if typ != "OK":
        _close(imap)
        raise MailboxError(f"«{box.folder}» papkasi topilmadi.")
    return imap


def _close(imap):
    try:
        imap.logout()
    except (OSError, imaplib.IMAP4.error):
        pass


def test_connection(box) -> int:
    """Number of messages in the folder; raises MailboxError."""
    imap = connect(box)
    try:
        _, data = imap.uid("search", None, "ALL")
        return len((data[0] or b"").split())
    finally:
        _close(imap)


def fetch_new(box, limit=25):
    """Yields (uid, raw bytes) of messages after box.last_uid. The first run starts with today's mail."""
    imap = connect(box)
    try:
        validity = (imap.response("UIDVALIDITY")[1] or [b""])[0] or b""
        validity = validity.decode()
        if validity != box.uid_validity:  # the server renumbered the folder, or this is the first run
            box.uid_validity, box.last_uid = validity, 0
        if box.last_uid:
            criteria = f"UID {box.last_uid + 1}:*"
        else:
            months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
            # one day extra: the server may count days in another time zone; duplicates are filtered later
            today = timezone.localdate() - timedelta(days=1)
            criteria = f"SINCE {today.day}-{months[today.month - 1]}-{today.year}"
        typ, data = imap.uid("search", None, criteria)
        if typ != "OK":
            raise MailboxError("Pochta qutisidan qidirib bo'lmadi.")
        # "n:*" always returns the newest message, even when it is older than n
        uids = sorted(int(u) for u in (data[0] or b"").split() if int(u) > box.last_uid)
        for uid in uids[:limit]:
            typ, parts = imap.uid("fetch", str(uid), "(BODY.PEEK[])")  # PEEK: does not mark as read
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None) if typ == "OK" else None
            yield uid, raw
    except (OSError, imaplib.IMAP4.error) as exc:
        raise MailboxError("Pochta serveri bilan aloqa uzildi.") from exc
    finally:
        _close(imap)


def parse(raw: bytes) -> dict:
    msg: EmailMessage = email.message_from_bytes(raw, policy=policy)
    received = None
    try:
        received = email.utils.parsedate_to_datetime(str(msg.get("Date", "")))
        if received.tzinfo is None:
            received = timezone.make_aware(received)
    except (TypeError, ValueError):
        pass
    subject = str(msg.get("Subject", "") or "").replace("\x00", "")
    message_id = str(msg.get("Message-ID", "") or "").strip()
    return {
        "sender": str(msg.get("From", "") or "").replace("\x00", "")[:300],
        "subject": re.sub(r"\s+", " ", subject)[:500],
        "body": _body(msg)[:20_000],
        "received_at": received or timezone.now(),
        # some systems send no Message-ID; the content itself then identifies the message
        "message_id": (message_id or f"sha256:{hashlib.sha256(raw).hexdigest()}")[:500],
        "attachments": list(_attachments(msg)),
        "codes": [c.upper() for c in CODE.findall(subject)],
    }


def _body(msg):
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except (LookupError, UnicodeError, KeyError):
        return ""
    if part.get_content_type() == "text/html":
        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
        text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", text)
        text = re.sub(r"<[^>]+>", " ", text)
        import html

        text = html.unescape(text)
    return re.sub(r"\n\s*\n+", "\n\n", text.replace("\x00", "")).strip()


def _attachments(msg):
    for part in msg.walk():
        if part.is_multipart():
            continue
        name, kind = part.get_filename(), part.get_content_type()
        disposition = part.get_content_disposition()
        if not name and (disposition != "attachment" and not kind.startswith("image/")
                         and kind != "application/pdf"):
            continue
        data = part.get_payload(decode=True) or b""
        if disposition != "attachment" and kind.startswith("image/") and len(data) < MIN_INLINE_IMAGE:
            continue
        yield re.sub(r"[\x00-\x1f/\\]", "_", name or "ilova")[-200:], data
