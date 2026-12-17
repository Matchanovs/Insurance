"""Claim statuses, in two parts of the dashboard.

Part 1, "Kelib tushgan arizalar": claims still being put together or checked.
Part 2, "Qabul qilinganlar": claims staff accepted; their documents are read
into a table (Gemini) and they go on to payment.

The texts sent to the claimant when staff change a status are here too.
"""
from __future__ import annotations

import html

PART1 = ["collecting", "complete", "in_review", "needs_docs", "rejected", "closed"]
PART2 = ["accepted", "approved", "partial", "pay_denied", "paid"]
ALL = PART1 + PART2

# Statuses in which the claimant can still add files and (re)submit.
FILLABLE = ("collecting", "complete", "needs_docs")
# Never submitted: the claimant may still cancel, and staff do not see it yet.
UNSENT = ("collecting", "complete")
# Part 2 statuses that close the review (the review deadline no longer runs).
DECIDED = ("approved", "partial", "pay_denied", "paid")
# Part 1 statuses that wait on staff.
TO_REVIEW = ("in_review", "complete")

LABELS = {
    "collecting": "Hujjat kutilmoqda",
    "complete": "Hujjatlar to'liq (yuborilmagan)",
    "in_review": "Mijoz yubordi, tekshirish kerak",
    "needs_docs": "Kamchilik bor, mijozdan kutilmoqda",
    "rejected": "Rad etildi",
    "closed": "Yopilgan",
    "cancelled": "Mijoz bekor qilgan",
    "accepted": "Qabul qilindi",
    "approved": "To'lovga tasdiqlandi",
    "partial": "Qisman to'lanadi",
    "pay_denied": "To'lov rad etildi",
    "paid": "To'landi",
}

# Status names the claimant sees in the bot.
CLIENT_LABELS = {
    "collecting": {"uz": "Hujjatlar yig'ilmoqda, hali yuborilmagan", "ru": "Сбор документов, ещё не отправлено",
                   "en": "Collecting documents, not submitted yet"},
    "complete": {"uz": "Hujjatlar yig'ilmoqda, hali yuborilmagan", "ru": "Сбор документов, ещё не отправлено",
                 "en": "Collecting documents, not submitted yet"},
    "in_review": {"uz": "Ko'rib chiqilmoqda", "ru": "На рассмотрении", "en": "Under review"},
    "needs_docs": {"uz": "Qo'shimcha hujjat kerak", "ru": "Нужны дополнительные документы",
                   "en": "Additional documents needed"},
    "rejected": {"uz": "Rad etildi", "ru": "Отклонено", "en": "Declined"},
    "closed": {"uz": "Yakunlangan", "ru": "Завершено", "en": "Closed"},
    "cancelled": {"uz": "Bekor qilingan", "ru": "Отменено", "en": "Cancelled"},
    "accepted": {"uz": "Hujjatlar qabul qilindi, ko'rib chiqilmoqda", "ru": "Документы приняты, на рассмотрении",
                 "en": "Documents accepted, under review"},
    "approved": {"uz": "To'lovga tasdiqlandi", "ru": "Одобрено к выплате", "en": "Approved for payment"},
    "partial": {"uz": "Qisman to'lanadi", "ru": "Будет оплачено частично", "en": "Will be paid in part"},
    "pay_denied": {"uz": "To'lov rad etildi", "ru": "В выплате отказано", "en": "Payment declined"},
    "paid": {"uz": "To'landi", "ru": "Выплачено", "en": "Paid"},
}

# What the claimant is told when staff move the claim to a status.
_NOTICE = {
    "needs_docs": {
        "uz": "<b>Arizangiz bo'yicha qo'shimcha hujjat kerak</b>\n\nMurojaat raqami: <b>{ref}</b>\n\n{note}\n\n"
              "Hujjatlarni shu yerga yuboring, so'ng «Tekshirish va yuborish» tugmasini bosing.",
        "ru": "<b>По вашему заявлению нужны дополнительные документы</b>\n\nНомер обращения: <b>{ref}</b>\n\n{note}\n\n"
              "Отправьте документы сюда, затем нажмите «Проверить и отправить».",
        "en": "<b>We need more documents for your claim</b>\n\nReference number: <b>{ref}</b>\n\n{note}\n\n"
              "Please send the documents here, then press \"Review and submit\".",
    },
    "_status": {
        "uz": "<b>Arizangiz holati o'zgardi</b>\n\nMurojaat raqami: <b>{ref}</b>\nHolati: <b>{status}</b>{note}",
        "ru": "<b>Статус вашего заявления изменился</b>\n\nНомер обращения: <b>{ref}</b>\nСтатус: <b>{status}</b>{note}",
        "en": "<b>Your claim status has changed</b>\n\nReference number: <b>{ref}</b>\nStatus: <b>{status}</b>{note}",
    },
}
STAFF_MESSAGE = {"uz": "Apex Life Insurance xodimi:", "ru": "Сотрудник Apex Life Insurance:",
                 "en": "Apex Life Insurance staff:"}
_NOTE_LABEL = {"uz": "Izoh", "ru": "Комментарий", "en": "Comment"}


def label(status: str) -> str:
    return LABELS.get(status, status)


def part_of(status: str) -> int:
    return 2 if status in PART2 else 1


def client_label(status: str, lang: str) -> str:
    texts = CLIENT_LABELS.get(status) or CLIENT_LABELS["closed"]
    return texts.get(lang) or texts["uz"]


def notice(status: str, ref: str, note: str, lang: str) -> str:
    """The Telegram (HTML) text the claimant gets for a status change."""
    lang = lang if lang in ("uz", "ru", "en") else "uz"
    note = (note or "").strip()
    if status == "needs_docs":
        return _NOTICE["needs_docs"][lang].format(ref=html.escape(ref, quote=False), note=html.escape(note, quote=False))
    extra = f"\n\n{_NOTE_LABEL[lang]}: {html.escape(note, quote=False)}" if note else ""
    return _NOTICE["_status"][lang].format(ref=html.escape(ref, quote=False), status=client_label(status, lang), note=extra)
