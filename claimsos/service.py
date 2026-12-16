"""The claim intake logic shared by email, Telegram and the staff dashboard."""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from dataclasses import dataclass

from . import classify as clf
from .checker import CheckResult, FileInfo, check_claim
from .config import Settings
from .extract import extract, kind_for
from .gemini import GeminiClassifier, GeminiError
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
        self.gemini = (
            GeminiClassifier(settings.gemini_api_key, settings.gemini_model) if settings.gemini_enabled else None
        )

    def _classify(self, product: Product, filename: str, data: bytes, mime: str | None, text: str):
        """Return (doc_types, extra_problems, fields, classified_by)."""
        if self.gemini is not None and data:
            started = time.monotonic()
            try:
                r = self.gemini.classify(product, filename, data, mime, text)
                log.info("Gemini answered in %.1fs", time.monotonic() - started)
                return r.doc_types, r.problems, r.fields, "gemini"
            except GeminiError as exc:
                log.warning("Gemini failed after %.1fs, using rules: %s", time.monotonic() - started, exc)
            if not text.strip():
                # OCR was skipped because Gemini was expected to read the file
                text = extract(data, filename, mime).text
        return clf.classify(product, filename, text), [], {}, "rules"

    def _gemini_reads(self, filename: str, mime: str | None) -> bool:
        """True when Gemini will look at the file itself, so OCR can be skipped."""
        return self.gemini is not None and kind_for(filename, mime) in ("image", "pdf")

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
