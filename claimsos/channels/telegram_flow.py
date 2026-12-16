"""Telegram conversation logic, kept free of the Telegram library so it can be
tested. ``telegram_bot.py`` connects it to a real bot.

Flow:
  /start -> pick the insurance type -> bot lists the documents needed
  claimant sends files (photos or PDFs); each one is recognised at once,
  and if it isn't, the bot asks what it is (buttons = manual entry)
  "Check" button -> bot asks the yes/no questions it needs, then replies
  with what is received and what is missing.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..replies import langs_for
from ..service import ClaimsService

UI = {
    "welcome": {"uz": "Assalomu alaykum! Sug'urta to'lovi uchun hujjatlarni shu yerda topshirishingiz mumkin. Sug'urta turini tanlang:",
                "ru": "Здравствуйте! Здесь можно подать документы на страховую выплату. Выберите вид страхования:",
                "en": "Hello! You can submit documents for an insurance claim here. Choose the insurance type:"},
    "continue": {"uz": "Sizda ochiq murojaat bor: {ref}. Davom ettirasizmi?",
                 "ru": "У вас есть открытое обращение: {ref}. Продолжить?",
                 "en": "You have an open claim: {ref}. Continue it?"},
    "btn_continue": {"uz": "Davom ettirish", "ru": "Продолжить", "en": "Continue"},
    "btn_new": {"uz": "Yangi murojaat", "ru": "Новое обращение", "en": "New claim"},
    "btn_check": {"uz": "✅ Tekshirish", "ru": "✅ Проверить", "en": "✅ Check"},
    "btn_yes": {"uz": "Ha", "ru": "Да", "en": "Yes"},
    "btn_no": {"uz": "Yo'q", "ru": "Нет", "en": "No"},
    "btn_other": {"uz": "Boshqa hujjat", "ru": "Другой документ", "en": "Other document"},
    "started": {"uz": "Murojaat raqami: {ref}. Quyidagi hujjatlarni yuboring (rasm yoki PDF), so'ng \"Tekshirish\" tugmasini bosing:",
                "ru": "Номер обращения: {ref}. Отправьте документы (фото или PDF), затем нажмите «Проверить»:",
                "en": "Claim reference: {ref}. Send these documents (photo or PDF), then press \"Check\":"},
    "if_needed": {"uz": "kerak bo'lsa", "ru": "если требуется", "en": "if needed"},
    "got": {"uz": "Qabul qilindi: {name}", "ru": "Получено: {name}", "en": "Received: {name}"},
    "got_dup": {"uz": "Bu fayl avval yuborilgan.", "ru": "Этот файл уже был отправлен.", "en": "This file was already sent."},
    "what_is": {"uz": "\"{file}\" qanday hujjat?", "ru": "Что это за документ: «{file}»?", "en": "Which document is \"{file}\"?"},
    "problem": {"uz": "\"{file}\": {reason}", "ru": "«{file}»: {reason}", "en": "\"{file}\": {reason}"},
    "choose_first": {"uz": "Avval sug'urta turini tanlang:", "ru": "Сначала выберите вид страхования:", "en": "First choose the insurance type:"},
    "help": {"uz": "Hujjatlarni rasm yoki PDF qilib yuboring. Tekshirish uchun /check, yangi murojaat uchun /new.",
             "ru": "Отправляйте документы фото или PDF. Проверка: /check, новое обращение: /new.",
             "en": "Send documents as photos or PDFs. Check: /check, new claim: /new."},
    "noted": {"uz": "Belgilandi.", "ru": "Отмечено.", "en": "Noted."},
}


@dataclass
class Out:
    text: str
    buttons: list[list[tuple[str, str]]] = field(default_factory=list)   # rows of (label, callback_data)


class TelegramFlow:
    def __init__(self, service: ClaimsService):
        self.svc = service
        self.store = service.store

    # ---- text helpers -------------------------------------------------------
    @property
    def langs(self) -> list[str]:
        return langs_for(self.svc.settings.reply_language)

    def ui(self, key: str, **kw) -> str:
        return "\n".join(UI[key][l].format(**kw) for l in self.langs)

    def label(self, key: str) -> str:
        return " / ".join(UI[key][l] for l in self.langs)

    def _name(self, obj) -> str:
        return " / ".join(dict.fromkeys(obj.name(l) for l in self.langs))

    def _check_button(self) -> list[list[tuple[str, str]]]:
        return [[(self.label("btn_check"), "check")]]

    def _product_buttons(self) -> list[list[tuple[str, str]]]:
        return [[(self._name(p), f"p:{p.id}")] for p in self.svc.products.values()]

    # ---- commands -------------------------------------------------------------
    def start(self, chat_id: str, name: str | None) -> list[Out]:
        claim = self.store.open_claim_for("telegram", chat_id)
        if claim and claim["product_id"]:
            return [Out(self.ui("continue", ref=claim["ref"]),
                        [[(self.label("btn_continue"), f"cont:{claim['id']}"), (self.label("btn_new"), "new")]])]
        return [Out(self.ui("welcome"), self._product_buttons())]

    def new(self, chat_id: str) -> list[Out]:
        self.store.tg_set(chat_id, None)
        return [Out(self.ui("welcome"), self._product_buttons())]

    def help(self) -> list[Out]:
        return [Out(self.ui("help"), self._check_button())]

    def _current_claim(self, chat_id: str):
        claim_id, _ = self.store.tg_get(chat_id)
        claim = self.store.claim(claim_id) if claim_id else None
        if claim is None or claim["status"] not in ("collecting", "complete"):
            claim = self.store.open_claim_for("telegram", chat_id)
        return claim

    def choose_product(self, chat_id: str, name: str | None, product_id: str) -> list[Out]:
        if product_id not in self.svc.products:
            return [Out(self.ui("choose_first"), self._product_buttons())]
        claim_id, pending = self.store.tg_get(chat_id)
        claim = self.store.claim(claim_id) if claim_id else None
        if claim is None or claim["product_id"] or claim["status"] != "collecting":
            claim = self.store.create_claim("telegram", chat_id, name, None)
        self.svc.set_product(claim["id"], product_id)
        self.store.tg_set(chat_id, claim["id"])
        product = self.svc.products[product_id]
        lines = [self.ui("started", ref=claim["ref"]), ""]
        for d in product.documents:
            if not d.required:
                continue
            extra = f" ({' / '.join(UI['if_needed'][l] for l in self.langs)})" if d.when else ""
            lines.append(f"• {self._name(d)}{extra}")
        outs = [Out("\n".join(lines), self._check_button())]
        # files that arrived before the product was chosen
        if self.store.files(claim["id"]):
            outs += self.check(chat_id)
        return outs

    def continue_claim(self, chat_id: str, claim_id: int) -> list[Out]:
        claim = self.store.claim(claim_id)
        if not claim or claim["contact"] != chat_id:
            return self.new(chat_id)
        self.store.tg_set(chat_id, claim["id"])
        return self.check(chat_id)

    # ---- files ----------------------------------------------------------------
    def file(self, chat_id: str, name: str | None, filename: str, data: bytes, mime: str | None) -> list[Out]:
        claim = self._current_claim(chat_id)
        if claim is None:
            claim = self.store.create_claim("telegram", chat_id, name, None)
            self.store.tg_set(chat_id, claim["id"])
        res = self.svc.ingest_file(claim, filename, data, mime)
        product = self.svc.product(claim)
        if res.duplicate:
            return [Out(self.ui("got_dup"))]
        if res.problems:
            from ..replies import problem_text
            reason = " / ".join(", ".join(problem_text(p, l) for p in res.problems) for l in self.langs)
            outs = [Out(self.ui("problem", file=res.filename, reason=reason))]
            if not {"empty", "unreadable", "password_protected", "unsupported_type", "too_large"} & set(res.problems):
                outs += self._ack(product, res)
            return outs
        if product is None:
            return [Out(self.ui("choose_first"), self._product_buttons())]
        return self._ack(product, res)

    def _ack(self, product, res) -> list[Out]:
        if product is None:
            return [Out(self.ui("choose_first"), self._product_buttons())]
        if res.doc_types:
            names = ", ".join(self._name(product.document(d)) for d in res.doc_types)
            return [Out(self.ui("got", name=names), self._check_button())]
        rows = [[(self._name(d), f"t:{res.file_id}:{d.id}")] for d in product.documents]
        rows.append([(self.label("btn_other"), f"t:{res.file_id}:-")])
        return [Out(self.ui("what_is", file=res.filename), rows)]

    def tag_file(self, chat_id: str, file_id: int, doc_id: str) -> list[Out]:
        f = self.store.file(file_id)
        claim = self.store.claim(f["claim_id"]) if f else None
        if not claim or claim["contact"] != chat_id:
            return []
        product = self.svc.product(claim)
        if doc_id == "-" or product is None or product.document(doc_id) is None:
            self.svc.set_file_types(file_id, [], by_staff=False)
            return [Out(self.ui("noted"), self._check_button())]
        # claimant's own choice: not marked as staff-verified
        self.svc.set_file_types(file_id, [doc_id], by_staff=False)
        return [Out(self.ui("got", name=self._name(product.document(doc_id))), self._check_button())]

    # ---- checking ---------------------------------------------------------------
    def check(self, chat_id: str) -> list[Out]:
        claim = self._current_claim(chat_id)
        if claim is None or not claim["product_id"]:
            return [Out(self.ui("choose_first"), self._product_buttons())]
        result = self.svc.check(claim["id"])
        if result and result.maybe_missing:
            _, qid = result.maybe_missing[0]
            product = self.svc.product(claim)
            q = "\n".join(product.question(qid, l) for l in self.langs)
            return [Out(q, [[(self.label("btn_yes"), f"q:{qid}:y"), (self.label("btn_no"), f"q:{qid}:n")]])]
        text = self.svc.reply_for(claim["id"], "telegram")
        self.svc.log_outgoing(claim["id"], "telegram", chat_id, None, text, "sent")
        result = self.svc.check(claim["id"])
        return [Out(text, [] if result.complete else self._check_button())]

    def answer(self, chat_id: str, qid: str, yes: bool) -> list[Out]:
        claim = self._current_claim(chat_id)
        if claim is None:
            return self.new(chat_id)
        self.svc.set_answer(claim["id"], qid, yes)
        return self.check(chat_id)

    # ---- callback router ----------------------------------------------------------
    def callback(self, chat_id: str, name: str | None, data: str) -> list[Out]:
        if data == "check":
            return self.check(chat_id)
        if data == "new":
            return self.new(chat_id)
        kind, _, rest = data.partition(":")
        if kind == "p":
            return self.choose_product(chat_id, name, rest)
        if kind == "cont":
            return self.continue_claim(chat_id, int(rest))
        if kind == "t":
            fid, _, doc = rest.partition(":")
            return self.tag_file(chat_id, int(fid), doc)
        if kind == "q":
            qid, _, yn = rest.rpartition(":")
            return self.answer(chat_id, qid, yn == "y")
        return self.help()
