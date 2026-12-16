"""Email intake: read claim emails over IMAP, check the attachments and answer
with the list of missing documents.

While EMAIL_AUTO_REPLY is false (the default) answers are only saved in the
dashboard outbox; staff can read them there and press Send.
"""
from __future__ import annotations

import email
import email.utils
import imaplib
import logging
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.policy import default as default_policy

from ..classify import detect_product
from ..products import for_channel
from ..replies import build_product_question
from ..service import ClaimsService

log = logging.getLogger(__name__)

REF_RE = re.compile(r"\bCLM-\d{6}-\d{4}\b", re.I)
MAX_AUTO_REPLIES_PER_DAY = 10
MIN_INLINE_IMAGE_BYTES = 8 * 1024   # smaller inline images are logos/signatures
NO_REPLY_RE = re.compile(r"(no-?reply|mailer-daemon|postmaster|bounce)", re.I)


def _plain_body(msg: EmailMessage) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except Exception:
        return ""
    if part.get_content_type() == "text/html":
        text = re.sub(r"<[^>]+>", " ", text)
    return text


def _is_automatic(msg: EmailMessage) -> bool:
    if (msg.get("Auto-Submitted", "no").lower() != "no"):
        return True
    if msg.get("X-Autoreply") or msg.get("X-Autorespond"):
        return True
    if (msg.get("Precedence", "").lower() in ("bulk", "junk", "list", "auto_reply")):
        return True
    if msg.get("List-Id") or msg.get("List-Unsubscribe"):
        return True
    return False


def _attachments(msg: EmailMessage) -> list[tuple[str, bytes, str]]:
    out = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        disp = (part.get_content_disposition() or "").lower()
        ctype = part.get_content_type()
        filename = part.get_filename()
        if ctype.startswith("text/") and not filename:
            continue        # the body itself
        if disp not in ("attachment", "inline") and not filename:
            continue
        try:
            data = part.get_payload(decode=True) or b""
        except Exception:
            data = b""
        if disp == "inline" and ctype.startswith("image/") and len(data) < MIN_INLINE_IMAGE_BYTES:
            continue        # logo in an email signature
        if not filename:
            ext = {"image/jpeg": ".jpg", "image/png": ".png", "application/pdf": ".pdf"}.get(ctype, "")
            filename = f"attachment{ext}"
        out.append((filename, data, ctype))
    return out


class EmailChannel:
    def __init__(self, service: ClaimsService):
        self.svc = service
        self.s = service.settings

    # ---- processing one email (no network) ---------------------------------
    def process(self, raw: bytes) -> dict:
        """Handle one incoming email. Returns a small summary (for logs/tests)."""
        msg: EmailMessage = email.message_from_bytes(raw, policy=default_policy)
        msg_id = (msg.get("Message-ID") or "").strip()
        sender_name, sender = email.utils.parseaddr(msg.get("From", ""))
        sender = sender.lower()
        subject = str(msg.get("Subject", "") or "")
        summary = {"from": sender, "subject": subject, "action": None, "ref": None}

        if msg_id and not self.svc.store.mark_processed("email", msg_id):
            summary["action"] = "duplicate"
            return summary
        own = (self.s.email_from or self.s.imap_user or "").lower()
        if not sender or sender == own or NO_REPLY_RE.search(sender) or _is_automatic(msg):
            summary["action"] = "ignored"
            log.info("ignored automatic or own email from %s", sender)
            return summary

        body = _plain_body(msg)
        store = self.svc.store
        claim = None
        m = REF_RE.search(subject) or REF_RE.search(body[:2000])
        if m:
            found = store.claim_by_ref(m.group(0))
            # only the claimant's own address may add files to a claim; anyone else
            # starts a new claim, so a guessed reference reveals nothing
            if found and found["channel"] == "email" and found["contact"] == sender:
                claim = found
        if claim is None:
            claim = store.open_claim_for("email", sender)
        if claim is None:
            claim = store.create_claim("email", sender, sender_name or None, None)
        summary["ref"] = claim["ref"]
        self.svc.log_incoming(claim["id"], "email", sender, subject, body, msg_id)

        if not claim["product_id"]:
            pid = detect_product(for_channel(self.svc.products, "email"), subject, body)
            if pid:
                self.svc.set_product(claim["id"], pid)
                claim = store.claim(claim["id"])

        attachments = _attachments(msg)
        for filename, data, ctype in attachments:
            self.svc.ingest_file(claim, filename, data, ctype)
        summary["files"] = len(attachments)

        if not claim["product_id"] and attachments:
            # try the text of the documents, e.g. the policy names the product
            texts = [f["text_excerpt"] or "" for f in store.files(claim["id"])]
            pid = detect_product(for_channel(self.svc.products, "email"), *texts)
            if pid:
                self.svc.set_product(claim["id"], pid)
                claim = store.claim(claim["id"])

        if claim["product_id"]:
            reply = self.svc.reply_for(claim["id"], "email")
            summary["action"] = "checked"
        else:
            reply = build_product_question(claim["ref"], for_channel(self.svc.products, "email"), self.s.reply_language)
            summary["action"] = "asked_product"

        re_subject = subject if subject.lower().startswith(("re:", "на:")) else f"Re: {subject}" if subject else "Re:"
        if claim["ref"] not in re_subject.upper():
            re_subject = f"{re_subject} [{claim['ref']}]"
        summary["reply"] = reply
        summary["status"] = self._queue_or_send(claim["id"], sender, re_subject, reply, msg_id)
        return summary

    # ---- sending -----------------------------------------------------------
    def _queue_or_send(self, claim_id: int, to: str, subject: str, body: str, in_reply_to: str | None) -> str:
        if not self.s.email_auto_reply:
            self.svc.log_outgoing(claim_id, "email", to, subject, body, "outbox", in_reply_to=in_reply_to)
            return "outbox"
        if self.svc.store.count_out_today("email", to) >= MAX_AUTO_REPLIES_PER_DAY:
            self.svc.log_outgoing(claim_id, "email", to, subject, body, "outbox", in_reply_to=in_reply_to,
                                  error="daily auto-reply limit reached for this address")
            return "outbox"
        mid = self.svc.log_outgoing(claim_id, "email", to, subject, body, "outbox", in_reply_to=in_reply_to)
        return self.send_queued(mid)

    def build_email(self, to: str, subject: str, body: str, in_reply_to: str | None) -> EmailMessage:
        out = EmailMessage()
        out["From"] = email.utils.formataddr((self.s.company_name, self.s.email_from))
        out["To"] = to
        out["Subject"] = subject
        out["Auto-Submitted"] = "auto-replied"
        out["Message-ID"] = email.utils.make_msgid(domain=(self.s.email_from.split("@")[-1] or None))
        out["Date"] = email.utils.formatdate(localtime=True)
        if in_reply_to:
            out["In-Reply-To"] = in_reply_to
            out["References"] = in_reply_to
        out.set_content(body)
        return out

    def smtp_send(self, message: EmailMessage) -> None:  # pragma: no cover - network
        ctx = ssl.create_default_context()
        if self.s.smtp_starttls:
            with smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=30) as smtp:
                smtp.starttls(context=ctx)
                smtp.login(self.s.smtp_user, self.s.smtp_password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP_SSL(self.s.smtp_host, self.s.smtp_port, context=ctx, timeout=30) as smtp:
                smtp.login(self.s.smtp_user, self.s.smtp_password)
                smtp.send_message(message)

    def send_queued(self, msg_id: int) -> str:
        """Send one outbox email (used by auto-reply and the dashboard Send button)."""
        row = self.svc.store.message(msg_id)
        if row is None or row["status"] != "outbox" or row["channel"] != "email":
            return row["status"] if row else "missing"
        if not self.s.smtp_host:
            self.svc.store.update_message(msg_id, error="SMTP_HOST is not set")
            return "outbox"
        message = self.build_email(row["address"], row["subject"], row["body"], row["in_reply_to"])
        try:
            self.smtp_send(message)
        except Exception as exc:
            log.warning("email send failed: %s", exc)
            self.svc.store.update_message(msg_id, status="failed", error=str(exc)[:500])
            return "failed"
        from ..store import now
        self.svc.store.update_message(msg_id, status="sent", external_id=message["Message-ID"], sent_at=now(), error=None)
        return "sent"

    # ---- IMAP polling ------------------------------------------------------
    def poll_once(self) -> int:  # pragma: no cover - network
        """Fetch new emails once. Uses BODY.PEEK so nothing is marked as read."""
        s = self.s
        count = 0
        with imaplib.IMAP4_SSL(s.imap_host, s.imap_port, ssl_context=ssl.create_default_context()) as imap:
            imap.login(s.imap_user, s.imap_password)
            typ, data = imap.select(s.imap_folder, readonly=True)
            if typ != "OK":
                raise RuntimeError(f"cannot open folder {s.imap_folder}")
            uidvalidity = None
            typ, resp = imap.status(s.imap_folder, "(UIDVALIDITY)")
            if typ == "OK" and resp and resp[0]:
                m = re.search(rb"UIDVALIDITY (\d+)", resp[0])
                uidvalidity = m.group(1).decode() if m else None
            key = f"imap:{s.imap_user}:{s.imap_folder}:{uidvalidity}"
            last_uid = int(self.svc.store.kv_get(key, "0") or 0)
            if last_uid == 0:
                # first run: start from EMAIL_SINCE, or from today, never the whole history
                since = s.email_since or __import__("time").strftime("%d-%b-%Y")
                typ, data = imap.uid("search", None, "SINCE", since)
            else:
                typ, data = imap.uid("search", None, f"UID {last_uid + 1}:*")
            uids = [int(u) for u in (data[0].split() if data and data[0] else []) if int(u) > last_uid]
            for uid in sorted(uids)[:50]:
                typ, fetched = imap.uid("fetch", str(uid), "(BODY.PEEK[])")
                raw = next((part[1] for part in fetched if isinstance(part, tuple)), None)
                if raw:
                    try:
                        self.process(raw)
                        count += 1
                    except Exception:
                        log.exception("failed to process email uid %s", uid)
                self.svc.store.kv_set(key, str(uid))
        return count
