"""The claim intake logic shared by email, Telegram and the staff dashboard."""
from __future__ import annotations

import hashlib
import html
import re
import json
import logging
import sqlite3
import time
from dataclasses import dataclass

import threading

from . import classify as clf
from . import statuses as st
from .checker import CheckResult, FileInfo, check_claim
from .config import Settings
from .extract import extract, kind_for
from .ai import AIError, build_reader
from .products import Product, load_products
from .replies import build_reply
from .store import Store, now

log = logging.getLogger(__name__)


@dataclass
class IngestResult:
    file_id: int
    filename: str
    doc_types: list[str]
    problems: list[str]
    duplicate: bool


class ClaimsService:
    def __init__(self, settings: Settings, store: Store | None = None, products: dict[str, Product] | None = None):
        self.settings = settings
        self.store = store or Store(settings.db_path, settings.files_dir)
        self.products = products or load_products(settings.products_dir)
        self.on_complete = []   # callbacks(claim_row) e.g. notify staff
        self.on_submit = []     # callbacks(claim_row) when a claimant submits a claim for review
        # channel -> fn(claim_row, status, note) that tells the claimant; raises if it could not
        self.client_notifiers: dict = {}
        # channel -> fn(address, html_text) that sends a staff message from the dashboard chat
        self.chat_senders: dict = {}
        self.mailboxes = []     # mailboxes added on the Settings page (the Railway one is built by EmailChannel)
        self.text_overrides: dict = {}   # (key, lang) -> bot text changed on the Settings page
        self.restart_telegram = None     # async fn set by __main__ to apply a new bot token
        self.gemini = None      # the AI document reader (any provider), None when AI is off
        self.ai_error = ""
        self.reload_ai()

    def reload_ai(self) -> None:
        """Build the AI reader from the current settings (called again after Settings change)."""
        provider, key, model, base_url = self.settings.ai_config()
        try:
            self.gemini = build_reader(provider, key, model, base_url)
            self.ai_error = ""
        except AIError as exc:
            self.gemini, self.ai_error = None, str(exc)
            log.warning("AI is off: %s", exc)
        except Exception as exc:   # e.g. the provider's library is missing
            self.gemini, self.ai_error = None, "AI could not start"
            log.warning("AI could not start: %s", exc.__class__.__name__)

    @property
    def ai_label(self) -> str:
        if self.gemini is None:
            return ""
        return f"{self.gemini.provider} · {getattr(self.gemini, 'model', '')}"

    def _classify(self, product: Product, filename: str, data: bytes, mime: str | None, text: str):
        """Return (doc_types, extra_problems, fields, classified_by)."""
        if self.gemini is not None and data:
            started = time.monotonic()
            try:
                r = self.gemini.classify(product, filename, data, mime, text)
                log.info("AI (%s) answered in %.1fs", self.gemini.provider, time.monotonic() - started)
                return r.doc_types, r.problems, r.fields, "gemini"
            except AIError as exc:
                log.warning("AI failed after %.1fs, using rules: %s", time.monotonic() - started, exc)
            if not text.strip():
                # OCR was skipped because the AI was expected to read the file
                text = extract(data, filename, mime).text
        return clf.classify(product, filename, text), [], {}, "rules"

    def _gemini_reads(self, filename: str, mime: str | None) -> bool:
        """True when the AI will look at the file itself, so OCR can be skipped."""
        return self.gemini is not None and kind_for(filename, mime) in getattr(self.gemini, "reads", ("image", "pdf"))

    # ---- helpers ----------------------------------------------------------
    def product(self, claim: sqlite3.Row) -> Product | None:
        return self.products.get(claim["product_id"]) if claim["product_id"] else None

    def file_infos(self, claim_id: int) -> list[FileInfo]:
        return [
            FileInfo(
                id=r["id"],
                filename=r["filename"],
                doc_types=json.loads(r["doc_types"]),
                problems=json.loads(r["problems"]),
                duplicate_of=r["duplicate_of"],
            )
            for r in self.store.files(claim_id)
        ]

    # ---- intake -----------------------------------------------------------
    def ingest_file(self, claim: sqlite3.Row, filename: str, data: bytes, mime: str | None = None) -> IngestResult:
        filename = (filename or "file").strip() or "file"
        sha = hashlib.sha256(data).hexdigest()
        dup = self.store.file_by_hash(claim["id"], sha)
        problems: list[str] = []
        if len(data) > self.settings.max_file_mb * 1024 * 1024:
            problems.append("too_large")
            ex = None
        else:
            ex = extract(data, filename, mime, ocr=not self._gemini_reads(filename, mime))
            problems += ex.problems
        product = self.product(claim)
        auto, fields, by = [], {}, None
        blocking = {"empty", "unreadable", "password_protected", "unsupported_type", "too_large"}
        if product and ex and dup is None and not (set(problems) & blocking):
            auto, extra, fields, by = self._classify(product, filename, data, mime, ex.text)
            problems += [p for p in extra if p not in problems]
        elif product and ex and dup is not None:
            auto = json.loads(dup["doc_types"])
        path = self.store.save_file_bytes(claim["ref"], sha, filename, data) if "too_large" not in problems else None
        fid = self.store.add_file(
            claim["id"],
            filename=filename,
            mime=mime,
            size=len(data),
            sha256=sha,
            path=str(path or ""),
            kind=ex.kind if ex else None,
            doc_types=auto,
            auto_doc_types=auto,
            problems=problems,
            duplicate_of=dup["id"] if dup else None,
            text_excerpt=(ex.text[:4000] if ex else ""),
            classified_by=by,
            ai_fields=fields,
        )
        return IngestResult(fid, filename, auto, problems, dup is not None)

    def set_product(self, claim_id: int, product_id: str) -> None:
        """Set or change the product, then recognise every file again
        (types that staff set by hand are kept)."""
        if product_id not in self.products:
            raise ValueError(f"unknown product {product_id}")
        self.store.update_claim(claim_id, product_id=product_id)
        product = self.products[product_id]
        blocking = {"empty", "unreadable", "password_protected", "unsupported_type", "too_large"}
        for f in self.store.files(claim_id):
            problems = json.loads(f["problems"])
            if f["set_by_staff"] or f["duplicate_of"] or (set(problems) & blocking):
                continue
            data = b""
            if f["path"]:
                try:
                    data = open(f["path"], "rb").read()
                except OSError:
                    data = b""
            auto, extra, fields, by = self._classify(product, f["filename"], data, f["mime"], f["text_excerpt"] or "")
            problems += [p for p in extra if p not in problems]
            with self.store.tx() as c:
                c.execute(
                    "UPDATE files SET doc_types=?, auto_doc_types=?, problems=?, classified_by=?, ai_fields=? WHERE id=?",
                    (json.dumps(auto), json.dumps(auto), json.dumps(problems), by, json.dumps(fields), f["id"]),
                )

    def set_answer(self, claim_id: int, question: str, value: bool | None) -> None:
        claim = self.store.claim(claim_id)
        answers = self.store.answers(claim)
        answers[question] = value
        self.store.update_claim(claim_id, answers=answers)

    def set_file_types(self, file_id: int, doc_types: list[str], by_staff: bool = True) -> None:
        self.store.set_file_types(file_id, doc_types, by_staff)
        f = self.store.file(file_id)
        self.store.update_claim(f["claim_id"])

    # ---- checking ---------------------------------------------------------
    def check(self, claim_id: int) -> CheckResult | None:
        claim = self.store.claim(claim_id)
        product = self.product(claim)
        if product is None:
            return None
        result = check_claim(product, self.file_infos(claim_id), self.store.answers(claim))
        if result.complete and claim["status"] == "collecting":
            self.store.update_claim(claim_id, status="complete")
            claim = self.store.claim(claim_id)
            for cb in self.on_complete:
                try:
                    cb(claim)
                except Exception:  # pragma: no cover
                    log.exception("on_complete callback failed")
        elif not result.complete and claim["status"] == "complete":
            self.store.update_claim(claim_id, status="collecting")
        return result

    def reply_for(self, claim_id: int, channel: str, language: str | None = None) -> str | None:
        claim = self.store.claim(claim_id)
        product = self.product(claim)
        result = self.check(claim_id)
        if result is None or product is None:
            return None
        return build_reply(claim["ref"], product, result, language or self.settings.reply_language, channel,
                           self.settings.company_name)

    # ---- outgoing messages -------------------------------------------------
    def log_incoming(self, claim_id: int | None, channel: str, address: str, subject: str | None, body: str | None, external_id: str | None) -> None:
        self.store.add_message(
            claim_id=claim_id, direction="in", channel=channel, address=address,
            subject=subject, body=(body or "")[:20000], status="received", external_id=external_id,
        )

    def log_outgoing(self, claim_id: int | None, channel: str, address: str, subject: str | None, body: str,
                     status: str, external_id: str | None = None, in_reply_to: str | None = None, error: str | None = None) -> int:
        return self.store.add_message(
            claim_id=claim_id, direction="out", channel=channel, address=address, subject=subject, body=body,
            status=status, external_id=external_id, in_reply_to=in_reply_to, error=error,
            sent_at=now() if status == "sent" else None,
        )

    # ---- staff review (dashboard) ----------------------------------------------------
    def set_status(self, claim_id: int, status: str, note: str = "", notify: bool = True) -> str:
        """Staff move a claim to a status. Returns what happened to the claimant's message:
        "sent", "outbox", "failed: ..." or "not sent"."""
        if status not in st.ALL:
            raise ValueError(f"unknown status {status}")
        note = (note or "").strip()
        if status == "needs_docs" and not note:
            raise ValueError("write what is missing")
        claim = self.store.claim(claim_id)
        if claim is None:
            raise ValueError("no such claim")
        fields = {"status": status}
        if status == "needs_docs":
            fields["staff_note"] = note
        if status == "accepted":
            if claim["status"] not in st.PART2 or not claim["accepted_at"]:
                fields["accepted_at"] = now()           # the review deadline counts from here
            fields["decided_at"] = None
        elif status in st.DECIDED:
            if not claim["decided_at"]:
                fields["decided_at"] = now()
        else:
            fields["decided_at"] = None
        self.store.update_claim(claim_id, **fields)
        claim = self.store.claim(claim_id)
        if status in st.PART2 and claim_id and self.store.claim_data(claim_id)["state"] == "none":
            self.start_extraction(claim_id)
        if not notify:
            return "not sent"
        return self.notify_client(claim, status, note)

    def notify_client(self, claim, status: str, note: str = "") -> str:
        lang = "uz"
        if claim["channel"] == "telegram":
            lang = self.store.tg_lang(claim["contact"]) or "uz"
        elif self.settings.reply_language in ("uz", "ru", "en"):
            lang = self.settings.reply_language
        text = st.notice(status, claim["ref"], note, lang)
        plain = html.unescape(re.sub(r"</?[bi]>", "", text))
        if claim["channel"] == "email":
            subject = f"{claim['ref']}: " + st.client_label(status, lang)
            self.log_outgoing(claim["id"], "email", claim["contact"], subject, plain, "outbox")
            return "outbox"
        sender = self.client_notifiers.get(claim["channel"])
        if sender is None:
            self.log_outgoing(claim["id"], claim["channel"], claim["contact"], None, plain, "failed",
                              error="the bot is not running")
            return "failed: the bot is not running"
        try:
            sender(claim, status, text)
        except Exception as exc:
            self.log_outgoing(claim["id"], claim["channel"], claim["contact"], None, plain, "failed", error=str(exc)[:300])
            return f"failed: {str(exc)[:120]}"
        self.log_outgoing(claim["id"], claim["channel"], claim["contact"], None, plain, "sent")
        return "sent"

    def send_chat(self, channel: str, address: str, text: str) -> str:
        """A staff member writes to a claimant from the dashboard chat."""
        text = (text or "").strip()
        if not text:
            raise ValueError("empty message")
        last = self.store.latest_claim_for(channel, address)
        claim_id = last["id"] if last else None
        lang = (self.store.tg_lang(address) if channel == "telegram" else None) or "uz"
        head = st.STAFF_MESSAGE.get(lang, st.STAFF_MESSAGE["uz"])
        body = f"<b>{html.escape(head, quote=False)}</b>\n{html.escape(text, quote=False)}"
        sender = self.chat_senders.get(channel)
        if sender is None:
            self.log_outgoing(claim_id, channel, address, "chat", text, "failed", error="the bot is not running")
            return "failed: the bot is not running"
        try:
            sender(address, body)
        except Exception as exc:
            self.log_outgoing(claim_id, channel, address, "chat", text, "failed", error=str(exc)[:300])
            return f"failed: {str(exc)[:120]}"
        self.log_outgoing(claim_id, channel, address, "chat", text, "sent")
        return "sent"

    # ---- reading the documents into a table (part 2) -----------------------------------
    def start_extraction(self, claim_id: int, wait: bool = False) -> bool:
        if self.gemini is None:
            self.store.set_claim_data(claim_id, state="failed", error="AI o'chiq (Sozlamalarda AI kaliti yo'q)")
            return False
        if self.store.claim_data(claim_id)["state"] == "running":
            return False
        self.store.set_claim_data(claim_id, state="running", error=None)
        t = threading.Thread(target=self._extract, args=(claim_id,), daemon=True, name=f"extract-{claim_id}")
        t.start()
        if wait:
            t.join()
        return True

    def _extract(self, claim_id: int) -> None:
        try:
            claim = self.store.claim(claim_id)
            blocking = {"empty", "unreadable", "password_protected", "unsupported_type", "too_large"}
            per_file, errors = [], []
            for f in self.store.files(claim_id):
                if f["duplicate_of"] or set(json.loads(f["problems"])) & blocking or not f["path"]:
                    continue
                try:
                    data = open(f["path"], "rb").read()
                except OSError:
                    continue
                try:
                    out = self.gemini.extract_data(f["filename"], data, f["mime"], f["text_excerpt"] or "")
                except AIError as exc:
                    errors.append(f"{f['filename']}: {exc}")
                    continue
                per_file.append((f, json.loads(f["doc_types"]), out))
            fields = merge_fields(per_file, claim)
            current = self.store.claim_data(claim_id)
            for k in current["edited"]:          # staff's own values stay
                if k in current["fields"]:
                    fields[k] = current["fields"][k]
            self.store.clear_ai_items(claim_id)
            has_receipt = any("receipts" in types for _, types, _ in per_file)
            for f, types, out in per_file:
                if has_receipt and "receipts" not in types:
                    continue
                for it in out["items"]:
                    self.store.add_item(claim_id, it["name"], it["quantity"], it["unit_price"], it["amount"],
                                        file_id=f["id"], source="ai")
            state = "done" if per_file or not errors else "failed"
            self.store.set_claim_data(claim_id, fields=fields, state=state,
                                      error="; ".join(errors)[:1000] if errors else None)
            log.info("extraction for claim %s: %d file(s) read, %d failed", claim_id, len(per_file), len(errors))
        except Exception as exc:  # pragma: no cover
            log.exception("extraction failed for claim %s", claim_id)
            self.store.set_claim_data(claim_id, state="failed", error=str(exc)[:300])


# Which document to trust first for each value.
_PREFER = {
    "patient_name": ("application", "medical_report"),
    "policy_no": ("application",),
    "clinic": ("medical_report", "receipts"),
    "diagnosis": ("medical_report",),
    "icd10": ("medical_report",),
    "service_date": ("medical_report",),
    "payment_date": ("receipts",),
    "currency": ("receipts",),
}
FIELD_ORDER = ["patient_name", "policy_no", "clinic", "diagnosis", "icd10", "service_date",
               "receipt_no", "payment_date", "total_amount", "currency"]


def merge_fields(per_file, claim) -> dict:
    """One set of claim values from what each document showed."""
    fields: dict = {}
    for key in FIELD_ORDER:
        if key in ("receipt_no", "total_amount"):
            continue
        prefer = _PREFER.get(key, ())
        ranked = sorted(per_file, key=lambda x: min([prefer.index(t) for t in x[1] if t in prefer] or [99]))
        for _, _, out in ranked:
            v = out["fields"].get(key)
            if v not in (None, ""):
                fields[key] = v
                break
    receipts = [out for _, types, out in per_file if "receipts" in types] or [out for _, _, out in per_file]
    nos = [str(o["fields"]["receipt_no"]) for o in receipts if o["fields"].get("receipt_no")]
    if nos:
        fields["receipt_no"] = ", ".join(dict.fromkeys(nos))
    totals = [o["fields"].get("total_amount") for o in receipts if isinstance(o["fields"].get("total_amount"), (int, float))]
    if totals:
        fields["total_amount"] = round(sum(totals), 2)
    if not fields.get("policy_no") and claim is not None and claim["policy_no"]:
        fields["policy_no"] = claim["policy_no"]
    return fields
