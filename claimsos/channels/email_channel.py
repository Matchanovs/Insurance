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
from ..mailbox import Mailbox, env_mailbox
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
        self.status: dict[str, dict] = {}     # mailbox id -> last poll result (shown in Settings)

    # ---- the company's mailboxes ---------------------------------------------
    def boxes(self) -> list[Mailbox]:
        """The Railway mailbox (if set) and the ones added on the Settings page."""
        env = env_mailbox(self.s)
        return ([env] if env else []) + list(getattr(self.svc, "mailboxes", []))

    def box(self, box_id: str | None) -> Mailbox | None:
        return next((b for b in self.boxes() if b.id == box_id), None)

    def own_addresses(self) -> set[str]:
        own = {b.address.lower() for b in self.boxes()}
        own |= {a.lower() for a in (self.s.email_from, self.s.imap_user) if a}
        return own

    def sender_box(self, claim_id: int | None) -> Mailbox | None:
        """The mailbox a reply goes out from: the one the claim came in on, else the first that can send."""
        claim = self.svc.store.claim(claim_id) if claim_id else None
        want = claim["mailbox"] if claim is not None and "mailbox" in claim.keys() else None
        box = self.box(want)
        if box and box.can_send:
            return box
        return next((b for b in self.boxes() if b.can_send), None)

    # ---- processing one email (no network) ---------------------------------
    def process(self, raw: bytes, box: Mailbox | None = None) -> dict:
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
        if not sender or sender in self.own_addresses() or NO_REPLY_RE.search(sender) or _is_automatic(msg):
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
        if box is not None and claim["mailbox"] != box.id:
            store.set_claim_mailbox(claim["id"], box.id)
            claim = store.claim(claim["id"])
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

    def build_email(self, to: str, subject: str, body: str, in_reply_to: str | None,
                    box: Mailbox | None = None) -> EmailMessage:
        sender = (box.address if box else "") or self.s.email_from
        out = EmailMessage()
        out["From"] = email.utils.formataddr((self.s.company_name, sender))
        out["To"] = to
        out["Subject"] = subject
        out["Auto-Submitted"] = "auto-replied"
        out["Message-ID"] = email.utils.make_msgid(domain=(sender.split("@")[-1] or None))
        out["Date"] = email.utils.formatdate(localtime=True)
        if in_reply_to:
            out["In-Reply-To"] = in_reply_to
            out["References"] = in_reply_to
        out.set_content(body)
        return out

    @staticmethod
    def _smtp(box: Mailbox):  # pragma: no cover - network
        ctx = ssl.create_default_context()
        if box.smtp_starttls:
            smtp = smtplib.SMTP(box.smtp_host, box.smtp_port, timeout=30)
            smtp.starttls(context=ctx)
        else:
            smtp = smtplib.SMTP_SSL(box.smtp_host, box.smtp_port, context=ctx, timeout=30)
        smtp.login(*box.smtp_login)
        return smtp

    def smtp_send(self, message: EmailMessage, box: Mailbox) -> None:  # pragma: no cover - network
        with self._smtp(box) as smtp:
            smtp.send_message(message)

    @staticmethod
    def _imap(box: Mailbox):  # pragma: no cover - network
        imap = imaplib.IMAP4_SSL(box.imap_host, box.imap_port, ssl_context=ssl.create_default_context(), timeout=30)
        imap.login(box.login, box.password)
        return imap

    def test_box(self, box: Mailbox) -> list[str]:  # pragma: no cover - network
        """Log in to IMAP and SMTP once; returns problems in Uzbek (empty when both work)."""
        problems = []
        try:
            with self._imap(box) as imap:
                typ, _ = imap.select(box.imap_folder, readonly=True)
                if typ != "OK":
                    problems.append(f"IMAP: «{box.imap_folder}» papkasi ochilmadi")
        except imaplib.IMAP4.error:
            problems.append("IMAP: login yoki parol qabul qilinmadi")
        except Exception as exc:
            problems.append(f"IMAP: serverga ulanib bo'lmadi ({exc.__class__.__name__})")
        try:
            with self._smtp(box):
                pass
        except smtplib.SMTPAuthenticationError:
            problems.append("SMTP: login yoki parol qabul qilinmadi")
        except Exception as exc:
            problems.append(f"SMTP: serverga ulanib bo'lmadi ({exc.__class__.__name__})")
        return problems

    def send_queued(self, msg_id: int) -> str:
        """Send one outbox email (used by auto-reply and the dashboard Send button)."""
        row = self.svc.store.message(msg_id)
        if row is None or row["status"] != "outbox" or row["channel"] != "email":
            return row["status"] if row else "missing"
        box = self.sender_box(row["claim_id"])
        if box is None:
            self.svc.store.update_message(msg_id, error="Jo'natish uchun pochta qutisi sozlanmagan (Sozlamalar → Email)")
            return "outbox"
        message = self.build_email(row["address"], row["subject"], row["body"], row["in_reply_to"], box)
        try:
            self.smtp_send(message, box)
        except Exception as exc:
            log.warning("email send failed: %s", exc)
            self.svc.store.update_message(msg_id, status="failed", error=str(exc)[:500])
            return "failed"
        from ..store import now
        self.svc.store.update_message(msg_id, status="sent", external_id=message["Message-ID"], sent_at=now(), error=None)
        return "sent"

    # ---- IMAP polling ------------------------------------------------------
    def poll_once(self) -> int:  # pragma: no cover - network
        """Fetch new emails from every mailbox that can receive. One failing box doesn't stop the rest."""
        from ..store import now
        count = 0
        for box in self.boxes():
            if not box.can_receive:
                continue
            try:
                n = self.poll_box(box)
                count += n
                self.status[box.id] = {"at": now(), "ok": True, "new": n}
            except Exception as exc:
                text = "login yoki parol qabul qilinmadi" if isinstance(exc, imaplib.IMAP4.error) \
                    else exc.__class__.__name__
                self.status[box.id] = {"at": now(), "ok": False, "error": text}
                log.warning("email poll failed for mailbox %s: %s", box.id, text)
        return count

    def poll_box(self, box: Mailbox) -> int:  # pragma: no cover - network
        """Fetch new emails from one mailbox. Uses BODY.PEEK so nothing is marked as read."""
        count = 0
        with self._imap(box) as imap:
            typ, data = imap.select(box.imap_folder, readonly=True)
            if typ != "OK":
                raise RuntimeError(f"cannot open folder {box.imap_folder}")
            uidvalidity = None
            typ, resp = imap.status(box.imap_folder, "(UIDVALIDITY)")
            if typ == "OK" and resp and resp[0]:
                m = re.search(rb"UIDVALIDITY (\d+)", resp[0])
                uidvalidity = m.group(1).decode() if m else None
            key = f"imap:{box.login}:{box.imap_folder}:{uidvalidity}"
            last_uid = int(self.svc.store.kv_get(key, "0") or 0)
            if last_uid == 0:
                # first run: start from the mailbox's "since" date, or from today, never the whole history
                since = box.since or __import__("time").strftime("%d-%b-%Y")
                typ, data = imap.uid("search", None, "SINCE", since)
            else:
                typ, data = imap.uid("search", None, f"UID {last_uid + 1}:*")
            uids = [int(u) for u in (data[0].split() if data and data[0] else []) if int(u) > last_uid]
            for uid in sorted(uids)[:50]:
                typ, fetched = imap.uid("fetch", str(uid), "(BODY.PEEK[])")
                raw = next((part[1] for part in fetched if isinstance(part, tuple)), None)
                if raw:
                    try:
                        self.process(raw, box)
                        count += 1
                    except Exception:
                        log.exception("failed to process email uid %s", uid)
                self.svc.store.kv_set(key, str(uid))
        return count
