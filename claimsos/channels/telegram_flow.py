"""Telegram conversation logic, kept free of the Telegram library so it can be
tested. ``telegram_bot.py`` connects it to a real bot.

Flow:
  /start -> pick a language (when REPLY_LANGUAGE has more than one)
         -> pick the insurance type -> bot lists the documents needed
  claimant sends files (photos or PDFs, one by one or as an album); the bot
  answers once per batch with what it recognised and how many are still needed,
  and asks about any file it couldn't recognise (buttons = manual entry)
  "What's missing?" button -> bot asks the yes/no questions it needs, then
  replies with what is received and what is missing.

Every message goes out in the chat's one language.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from ..replies import langs_for, problem_text
from ..service import ClaimsService

BLOCKING = {"empty", "unreadable", "password_protected", "unsupported_type", "too_large"}
LANG_NAMES = {"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский", "en": "🇬🇧 English"}
AUTO_PHOTO_NAME = re.compile(r"^photo_[A-Za-z0-9_-]+\.jpg$")

UI = {
    "pick_lang": {"uz": "Tilni tanlang:", "ru": "Выберите язык:", "en": "Choose a language:"},
    "welcome": {"uz": "Assalomu alaykum! Bu yerda sug'urta to'lovi uchun hujjatlarni topshirasiz.\n\nQaysi sug'urta bo'yicha murojaat qilyapsiz?",
                "ru": "Здравствуйте! Здесь можно подать документы на страховую выплату.\n\nПо какой страховке вы обращаетесь?",
                "en": "Hello! Here you can send the documents for an insurance claim.\n\nWhich insurance is your claim for?"},
    "continue": {"uz": "Sizda ochiq murojaat bor: {ref}. Shuni davom ettiramizmi?",
                 "ru": "У вас есть открытое обращение {ref}. Продолжим его?",
                 "en": "You have an open claim, {ref}. Shall we continue it?"},
    "btn_continue": {"uz": "Davom ettirish", "ru": "Продолжить", "en": "Continue"},
    "btn_new": {"uz": "Yangi murojaat", "ru": "Новое обращение", "en": "New claim"},
    "btn_check": {"uz": "📋 Nima yetishmaydi?", "ru": "📋 Чего не хватает?", "en": "📋 What's missing?"},
    "btn_yes": {"uz": "Ha", "ru": "Да", "en": "Yes"},
    "btn_no": {"uz": "Yo'q", "ru": "Нет", "en": "No"},
    "btn_other": {"uz": "Boshqa hujjat", "ru": "Другой документ", "en": "Another document"},
    "started": {"uz": "Murojaat raqami: {ref}\n\nQuyidagi hujjatlarni rasm yoki PDF qilib yuboring, bittadan yoki bir nechtasini birga:",
                "ru": "Номер обращения: {ref}\n\nПришлите эти документы фото или PDF, по одному или сразу несколько:",
                "en": "Claim number: {ref}\n\nSend these documents as photos or PDF files, one at a time or several together:"},
    "started_tail": {"uz": "Har bir faylni tekshirib, nima qabul qilinganini aytaman.",
                     "ru": "Я проверю каждый файл и напишу, что получено.",
                     "en": "I'll check each file and tell you what I received."},
    "if_needed": {"uz": "kerak bo'lsa", "ru": "если требуется", "en": "if needed"},
    "got": {"uz": "✅ Qabul qilindi: {name}", "ru": "✅ Получено: {name}", "en": "✅ Received: {name}"},
    "got_but": {"uz": "✅ Qabul qilindi: {name}, lekin {reason}.", "ru": "✅ Получено: {name}, но {reason}.",
                "en": "✅ Received: {name}, but {reason}."},
    "dup": {"uz": "↩️ Bu fayl avval yuborilgan", "ru": "↩️ Этот файл уже был отправлен", "en": "↩️ You already sent this file"},
    "bad": {"uz": "⚠️ {reason}. Iltimos, qayta yuboring.", "ru": "⚠️ {reason}. Пожалуйста, пришлите ещё раз.",
            "en": "⚠️ {reason}. Please send it again."},
    "unknown": {"uz": "❓ Qaysi hujjatligini aniqlay olmadim", "ru": "❓ Не удалось определить документ",
                "en": "❓ I couldn't tell which document this is"},
    "what_is": {"uz": "❓ Bu qaysi hujjat? Aniqlay olmadim, ro'yxatdan tanlang:",
                "ru": "❓ Что это за документ? Не удалось определить, выберите из списка:",
                "en": "❓ Which document is this? I couldn't tell, please pick it from the list:"},
    "what_is_named": {"uz": "❓ \"{file}\" qaysi hujjat? Ro'yxatdan tanlang:",
                      "ru": "❓ Что за документ «{file}»? Выберите из списка:",
                      "en": "❓ Which document is \"{file}\"? Please pick it from the list:"},
    "photo_n": {"uz": "{n}-rasm", "ru": "Фото {n}", "en": "Photo {n}"},
    "left": {"uz": "Yana {n} ta hujjat kerak. Keyingisini yuboring yoki ro'yxatni ko'rish uchun tugmani bosing.",
             "ru": "Ещё нужно документов: {n}. Пришлите следующий или нажмите кнопку, чтобы увидеть список.",
             "en": "{n} more document(s) needed. Send the next one, or press the button to see the list."},
    "left_none": {"uz": "Barcha majburiy hujjatlar bor. Yakunlash uchun tugmani bosing.",
                  "ru": "Все обязательные документы есть. Нажмите кнопку, чтобы завершить.",
                  "en": "All required documents are here. Press the button to finish."},
    "choose_first": {"uz": "Sug'urta turini tanlang:", "ru": "Выберите вид страхования:", "en": "Choose the insurance type:"},
    "saved_first": {"uz": "📥 Fayllar saqlandi ({n} ta). Tekshirishim uchun avval sug'urta turini tanlang:",
                    "ru": "📥 Файлы сохранены ({n}). Чтобы я мог их проверить, сначала выберите вид страхования:",
                    "en": "📥 Files saved ({n}). So I can check them, first choose the insurance type:"},
    "help": {"uz": "Hujjatlarni rasm yoki PDF qilib shu yerga yuboring. Har birini tekshirib, nima qabul qilinganini aytaman. "
                   "\"Nima yetishmaydi?\" tugmasi qolgan hujjatlarni ko'rsatadi.\n\n/new — yangi murojaat\n/lang — tilni o'zgartirish",
             "ru": "Присылайте документы сюда фото или PDF. Я проверю каждый и напишу, что получено. "
                   "Кнопка «Чего не хватает?» покажет оставшиеся документы.\n\n/new — новое обращение\n/lang — сменить язык",
             "en": "Send your documents here as photos or PDF files. I'll check each one and tell you what I received. "
                   "The \"What's missing?\" button shows what's left.\n\n/new — new claim\n/lang — change language"},
    "saved_as": {"uz": "✅ Saqlandi: {name}", "ru": "✅ Сохранено: {name}", "en": "✅ Saved: {name}"},
    "noted_other": {"uz": "Belgilandi: boshqa hujjat. Uni mutaxassis ko'rib chiqadi.",
                    "ru": "Отмечено как другой документ, его посмотрит специалист.",
                    "en": "Marked as another document; a specialist will look at it."},
}

COMMANDS = {
    "uz": [("start", "Boshlash"), ("check", "Nima yetishmaydi?"), ("new", "Yangi murojaat"), ("lang", "Tilni o'zgartirish"), ("help", "Yordam")],
    "ru": [("start", "Начать"), ("check", "Чего не хватает?"), ("new", "Новое обращение"), ("lang", "Сменить язык"), ("help", "Помощь")],
    "en": [("start", "Start"), ("check", "What's missing?"), ("new", "New claim"), ("lang", "Change language"), ("help", "Help")],
}


@dataclass
class Out:
    text: str
    buttons: list[list[tuple[str, str]]] = field(default_factory=list)   # rows of (label, callback_data)
    reply_to: int | None = None   # Telegram message id this answers


@dataclass
class Incoming:
    filename: str
    data: bytes
    mime: str | None = None
    message_id: int | None = None


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


class TelegramFlow:
    def __init__(self, service: ClaimsService):
        self.svc = service
        self.store = service.store

    # ---- language ---------------------------------------------------------------
    @property
    def langs(self) -> list[str]:
        return langs_for(self.svc.settings.reply_language)

    def lang(self, chat_id: str, hint: str | None = None) -> str:
        """The chat's chosen language, else a guess from the Telegram app's language."""
        chosen = self.store.tg_lang(chat_id)
        if chosen in self.langs:
            return chosen
        hint = (hint or "").lower()[:2]
        return hint if hint in self.langs else self.langs[0]

    def _needs_lang(self, chat_id: str) -> bool:
        return len(self.langs) > 1 and self.store.tg_lang(chat_id) not in self.langs

    def pick_lang(self) -> list[Out]:
        text = " / ".join(UI["pick_lang"][l] for l in self.langs)
        return [Out(text, [[(LANG_NAMES[l], f"l:{l}") for l in self.langs]])]

    @staticmethod
    def ui(key: str, lang: str, **kw) -> str:
        return UI[key][lang].format(**kw)

    def _check_button(self, lang: str) -> list[list[tuple[str, str]]]:
        return [[(UI["btn_check"][lang], "check")]]

    def _product_buttons(self, lang: str) -> list[list[tuple[str, str]]]:
        return [[(p.name(lang), f"p:{p.id}")] for p in self.svc.products.values()]

    # ---- commands -------------------------------------------------------------
    def start(self, chat_id: str, name: str | None, hint: str | None = None) -> list[Out]:
        if self._needs_lang(chat_id):
            return self.pick_lang()
        lang = self.lang(chat_id, hint)
        claim = self.store.open_claim_for("telegram", chat_id)
        if claim and claim["product_id"]:
            return [Out(self.ui("continue", lang, ref=claim["ref"]),
                        [[(UI["btn_continue"][lang], f"cont:{claim['id']}"), (UI["btn_new"][lang], "new")]])]
        return [Out(self.ui("welcome", lang), self._product_buttons(lang))]

    def set_lang(self, chat_id: str, name: str | None, code: str) -> list[Out]:
        if code not in self.langs:
            return self.pick_lang()
        self.store.tg_set_lang(chat_id, code)
        return self.start(chat_id, name)

    def new(self, chat_id: str, hint: str | None = None) -> list[Out]:
        self.store.tg_set(chat_id, None)
        lang = self.lang(chat_id, hint)
        return [Out(self.ui("welcome", lang), self._product_buttons(lang))]

    def help(self, chat_id: str = "", hint: str | None = None) -> list[Out]:
        lang = self.lang(chat_id, hint) if chat_id else self.langs[0]
        return [Out(self.ui("help", lang), self._check_button(lang))]

    def text(self, chat_id: str, hint: str | None = None) -> list[Out]:
        """Any plain text message."""
        claim = self._current_claim(chat_id)
        if claim is None or not claim["product_id"]:
            return self.start(chat_id, None, hint)
        return self.help(chat_id, hint)

    def _current_claim(self, chat_id: str):
        claim_id, _ = self.store.tg_get(chat_id)
        claim = self.store.claim(claim_id) if claim_id else None
        if claim is None or claim["status"] not in ("collecting", "complete"):
            claim = self.store.open_claim_for("telegram", chat_id)
        return claim

    def choose_product(self, chat_id: str, name: str | None, product_id: str, hint: str | None = None) -> list[Out]:
        lang = self.lang(chat_id, hint)
        if product_id not in self.svc.products:
            return [Out(self.ui("choose_first", lang), self._product_buttons(lang))]
        claim_id, pending = self.store.tg_get(chat_id)
        claim = self.store.claim(claim_id) if claim_id else None
        if claim is None or claim["product_id"] or claim["status"] != "collecting":
            claim = self.store.create_claim("telegram", chat_id, name, None)
        self.svc.set_product(claim["id"], product_id)
        self.store.tg_set(chat_id, claim["id"])
        product = self.svc.products[product_id]
        lines = [self.ui("started", lang, ref=claim["ref"]), ""]
        for d in product.documents:
            if not d.required:
                continue
            extra = f" ({UI['if_needed'][lang]})" if d.when else ""
            lines.append(f"• {d.name(lang)}{extra}")
        lines += ["", self.ui("started_tail", lang)]
        outs = [Out("\n".join(lines), self._check_button(lang))]
        # files that arrived before the product was chosen
        if self.store.files(claim["id"]):
            outs += self.check(chat_id, hint)
        return outs

    def continue_claim(self, chat_id: str, claim_id: int, hint: str | None = None) -> list[Out]:
        claim = self.store.claim(claim_id)
        if not claim or claim["contact"] != chat_id:
            return self.new(chat_id, hint)
        self.store.tg_set(chat_id, claim["id"])
        return self.check(chat_id, hint)

    # ---- files ----------------------------------------------------------------
    def file(self, chat_id: str, name: str | None, filename: str, data: bytes, mime: str | None,
             hint: str | None = None, message_id: int | None = None) -> list[Out]:
        return self.files(chat_id, name, [Incoming(filename, data, mime, message_id)], hint)

    def files(self, chat_id: str, name: str | None, items: list[Incoming], hint: str | None = None) -> list[Out]:
        """Handle one file or an album: one answer for the batch, plus a
        question for each file that wasn't recognised."""
        lang = self.lang(chat_id, hint)
        claim = self._current_claim(chat_id)
        if claim is None:
            claim = self.store.create_claim("telegram", chat_id, name, None)
            self.store.tg_set(chat_id, claim["id"])
        if len(items) == 1:
            results = [self.svc.ingest_file(claim, items[0].filename, items[0].data, items[0].mime)]
        else:   # recognise the files of an album side by side
            with ThreadPoolExecutor(max_workers=min(4, len(items))) as pool:
                results = list(pool.map(lambda it: self.svc.ingest_file(claim, it.filename, it.data, it.mime), items))
        first = items[0].message_id
        product = self.svc.product(claim)
        if product is None:
            return [Out(self.ui("saved_first", lang, n=len(items)), self._product_buttons(lang), first)]

        single = len(items) == 1
        lines: list[str] = []
        questions: list[Out] = []
        n_photo = 0
        for it, res in zip(items, results):
            if AUTO_PHOTO_NAME.match(it.filename):
                n_photo += 1
                label = self.ui("photo_n", lang, n=n_photo)
            else:
                label = it.filename
            reason = ", ".join(problem_text(p, lang) for p in res.problems)
            names = ", ".join(product.document(d).name(lang) for d in res.doc_types if product.document(d))
            blocked = bool(set(res.problems) & BLOCKING)
            if res.duplicate:
                line = self.ui("dup", lang)
            elif blocked:
                line = self.ui("bad", lang, reason=_cap(reason))
            elif names and reason:
                line = self.ui("got_but", lang, name=names, reason=reason)
            elif names:
                line = self.ui("got", lang, name=names)
            elif reason:
                line = self.ui("bad", lang, reason=_cap(reason))
            else:
                line = self.ui("unknown", lang)
            if not res.duplicate and not names and not blocked:
                questions.append(self._type_question(product, res, it, lang, named=not single and it.message_id is None))
                if single and not reason:
                    return questions   # the question says it all
            lines.append(line if single else f"{label}: {line}")

        lines += ["", self._progress(claim["id"], lang)]
        return [Out("\n".join(lines), self._check_button(lang), first)] + questions

    def _type_question(self, product, res, it: Incoming, lang: str, named: bool) -> Out:
        rows = [[(d.name(lang), f"t:{res.file_id}:{d.id}")] for d in product.documents]
        rows.append([(UI["btn_other"][lang], f"t:{res.file_id}:-")])
        text = self.ui("what_is_named", lang, file=res.filename) if named else self.ui("what_is", lang)
        return Out(text, rows, it.message_id)

    def _progress(self, claim_id: int, lang: str) -> str:
        result = self.svc.check(claim_id)
        n = len(result.missing) if result else 0
        return self.ui("left", lang, n=n) if n else self.ui("left_none", lang)

    def tag_file(self, chat_id: str, file_id: int, doc_id: str, hint: str | None = None) -> list[Out]:
        lang = self.lang(chat_id, hint)
        f = self.store.file(file_id)
        claim = self.store.claim(f["claim_id"]) if f else None
        if not claim or claim["contact"] != chat_id:
            return []
        product = self.svc.product(claim)
        if doc_id == "-" or product is None or product.document(doc_id) is None:
            self.svc.set_file_types(file_id, [], by_staff=False)
            return [Out(self.ui("noted_other", lang), self._check_button(lang))]
        # claimant's own choice: not marked as staff-verified
        self.svc.set_file_types(file_id, [doc_id], by_staff=False)
        text = self.ui("saved_as", lang, name=product.document(doc_id).name(lang)) + "\n\n" + self._progress(claim["id"], lang)
        return [Out(text, self._check_button(lang))]

    # ---- checking ---------------------------------------------------------------
    def check(self, chat_id: str, hint: str | None = None) -> list[Out]:
        lang = self.lang(chat_id, hint)
        claim = self._current_claim(chat_id)
        if claim is None or not claim["product_id"]:
            return [Out(self.ui("choose_first", lang), self._product_buttons(lang))]
        result = self.svc.check(claim["id"])
        if result and result.maybe_missing:
            _, qid = result.maybe_missing[0]
            product = self.svc.product(claim)
            return [Out(product.question(qid, lang),
                        [[(UI["btn_yes"][lang], f"q:{qid}:y"), (UI["btn_no"][lang], f"q:{qid}:n")]])]
        text = self.svc.reply_for(claim["id"], "telegram", lang)
        self.svc.log_outgoing(claim["id"], "telegram", chat_id, None, text, "sent")
        result = self.svc.check(claim["id"])
        return [Out(text, [] if result.complete else self._check_button(lang))]

    def answer(self, chat_id: str, qid: str, yes: bool, hint: str | None = None) -> list[Out]:
        claim = self._current_claim(chat_id)
        if claim is None:
            return self.new(chat_id, hint)
        self.svc.set_answer(claim["id"], qid, yes)
        return self.check(chat_id, hint)

    # ---- callback router ----------------------------------------------------------
    def callback(self, chat_id: str, name: str | None, data: str, hint: str | None = None) -> list[Out]:
        if data == "check":
            return self.check(chat_id, hint)
        if data == "new":
            return self.new(chat_id, hint)
        kind, _, rest = data.partition(":")
        if kind == "l":
            return self.set_lang(chat_id, name, rest)
        if kind == "p":
            return self.choose_product(chat_id, name, rest, hint)
        if kind == "cont":
            return self.continue_claim(chat_id, int(rest), hint)
        if kind == "t":
            fid, _, doc = rest.partition(":")
            return self.tag_file(chat_id, int(fid), doc, hint)
        if kind == "q":
            qid, _, yn = rest.rpartition(":")
            return self.answer(chat_id, qid, yn == "y", hint)
        return self.help(chat_id, hint)
