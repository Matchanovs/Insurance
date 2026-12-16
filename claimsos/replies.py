"""Build the reply that tells the claimant what was received and what is missing.

Language is set with REPLY_LANGUAGE: ``uz``, ``ru``, ``en`` or ``uz+ru``
(both, Uzbek first).
"""
from __future__ import annotations

import html as _html

from .checker import CheckResult
from .products import Product

PROBLEMS = {
    "empty": {"uz": "fayl bo'sh", "ru": "файл пустой", "en": "the file is empty"},
    "unreadable": {"uz": "faylni ochib bo'lmadi", "ru": "файл не открывается", "en": "the file could not be opened"},
    "password_protected": {"uz": "fayl parol bilan himoyalangan", "ru": "файл защищён паролем", "en": "the file is password protected"},
    "unsupported_type": {"uz": "bu fayl turi qabul qilinmaydi (PDF, JPG yoki PNG yuboring)", "ru": "этот тип файла не принимается (пришлите PDF, JPG или PNG)", "en": "this file type is not accepted (send PDF, JPG or PNG)"},
    "low_resolution": {"uz": "rasm juda kichik yoki xira, aniqroq suratga oling", "ru": "изображение слишком маленькое или нечёткое, сфотографируйте чётче", "en": "the image is too small or blurry, please take a clearer photo"},
    "cut_off": {"uz": "sahifaning bir qismi kesilgan, butun sahifani suratga oling", "ru": "часть страницы обрезана, сфотографируйте страницу целиком", "en": "part of the page is cut off, please photograph the whole page"},
    "not_a_document": {"uz": "bu hujjatga o'xshamaydi", "ru": "это не похоже на документ", "en": "this does not look like a document"},
    "too_large": {"uz": "fayl juda katta", "ru": "файл слишком большой", "en": "the file is too large"},
}

T = {
    "greeting": {"uz": "Hurmatli mijoz, assalomu alaykum!", "ru": "Уважаемый клиент, здравствуйте!", "en": "Dear customer,"},
    "ref": {"uz": "Murojaat raqami: {ref} ({product}).", "ru": "Номер обращения: {ref} ({product}).", "en": "Claim reference: {ref} ({product})."},
    "received": {"uz": "Qabul qilingan hujjatlar:", "ru": "Полученные документы:", "en": "Documents received:"},
    "missing": {"uz": "Yetishmayotgan hujjatlar:", "ru": "Недостающие документы:", "en": "Documents still needed:"},
    "maybe": {"uz": "Tegishli bo'lsa, quyidagilar ham talab qilinadi:", "ru": "При необходимости также требуются:", "en": "If applicable, we also need:"},
    "if_yes": {"uz": "agar \"{q}\" savoliga javob \"ha\" bo'lsa", "ru": "если на вопрос «{q}» ответ «да»", "en": "if the answer to \"{q}\" is yes"},
    "problems": {"uz": "Quyidagi fayllarni qaytadan yuborishingizni so'raymiz:", "ru": "Просим повторно отправить следующие файлы:", "en": "Please send these files again:"},
    "unrecognised": {"uz": "Quyidagi fayllar mutaxassisimiz tomonidan ko'rib chiqiladi:", "ru": "Следующие файлы будут рассмотрены нашим специалистом:", "en": "The following files will be reviewed by our specialist:"},
    "complete": {"uz": "Barcha kerakli hujjatlar qabul qilindi. Murojaatingiz ko'rib chiqish uchun mutaxassisga yuborildi.", "ru": "Все необходимые документы получены. Ваше обращение передано специалисту на рассмотрение.", "en": "All required documents have been received. Your claim has been passed to a specialist for review."},
    "how_to_send_email": {"uz": "Hujjatlarni shu xatga javob qilib yuboring, mavzudagi {ref} raqamini o'chirmang.", "ru": "Пришлите документы ответом на это письмо, не удаляя номер {ref} из темы.", "en": "Reply to this email with the documents and keep {ref} in the subject."},
    "how_to_send_tg": {"uz": "Yetishmayotgan hujjatlarni shu yerga rasm yoki PDF ko'rinishida yuborishingizni so'raymiz.", "ru": "Просим отправить недостающие документы сюда в виде фото или PDF.", "en": "Please send the missing documents here as photos or PDF files."},
    "which_product": {"uz": "Qaysi sug'urta turi bo'yicha murojaat qilyapsiz? Javobingizda yozing: {options}.", "ru": "По какому виду страхования обращение? Укажите в ответе: {options}.", "en": "Which insurance is this claim for? Please write in your reply: {options}."},
    "regards": {"uz": "Hurmat bilan,\n{company}", "ru": "С уважением,\n{company}", "en": "Kind regards,\n{company}"},
    "auto": {"uz": "Bu xabar avtomatik yuborildi.", "ru": "Это сообщение отправлено автоматически.", "en": "This message was sent automatically."},
}


def langs_for(setting: str) -> list[str]:
    out = [l for l in (setting or "uz+ru").replace(",", "+").split("+") if l in ("uz", "ru", "en")]
    return out or ["uz", "ru"]


def t(key: str, lang: str, **kw) -> str:
    return T[key][lang].format(**kw)


def problem_text(code: str, lang: str) -> str:
    return PROBLEMS.get(code, {}).get(lang, code)


def _one_language(lang: str, ref: str, product: Product, result: CheckResult, channel: str,
                  company: str = "") -> str:
    tg = channel == "telegram"          # Telegram text is HTML; email is plain text
    e = (lambda x: _html.escape(str(x), quote=False)) if tg else str
    head = (lambda x: f"<b>{x}</b>") if tg else (lambda x: x)
    lines = [] if tg else [t("greeting", lang), ""]
    if tg:
        lines += [head(f"{e(ref)} · {e(product.name(lang))}"), ""]
    else:
        lines += [t("ref", lang, ref=ref, product=product.name(lang)), ""]
    if result.received:
        lines.append(head(t("received", lang)))
        lines += [f"✓ {e(d.name(lang))}" for d in result.received]
        lines.append("")
    if result.complete and not result.unrecognised:
        lines.append(t("complete", lang))
    else:
        if result.missing:
            lines.append(head(t("missing", lang)))
            lines += [f"• {e(d.name(lang))}" for d in result.missing]
            lines.append("")
        if result.maybe_missing:
            lines.append(head(t("maybe", lang)))
            for d, q in result.maybe_missing:
                lines.append(f"• {e(d.name(lang))} ({e(t('if_yes', lang, q=product.question(q, lang)))})")
            lines.append("")
        bad = [f for f in result.problem_files if f.problems]
        if bad:
            lines.append(head(t("problems", lang)))
            for f in bad:
                reasons = ", ".join(problem_text(p, lang) for p in f.problems)
                lines.append(f"• {e(f.filename)}: {e(reasons)}")
            lines.append("")
        if result.unrecognised:
            lines.append(head(t("unrecognised", lang)))
            lines += [f"• {e(f.filename)}" for f in result.unrecognised]
            lines.append("")
        if result.complete:
            lines.append(t("complete", lang))
        else:
            lines.append(t("how_to_send_email" if channel == "email" else "how_to_send_tg", lang, ref=ref))
    note = product.notes.get(lang)
    if note:
        lines += ["", e(note)]
    if company and (not tg or result.complete):
        lines += ["", t("regards", lang, company=e(company))]
    return "\n".join(lines).strip()


def build_reply(ref: str, product: Product, result: CheckResult, language: str, channel: str,
                company: str = "") -> str:
    parts = [_one_language(l, ref, product, result, channel, company) for l in langs_for(language)]
    body = "\n\n— — —\n\n".join(parts)
    if channel == "email":
        body += "\n\n" + " / ".join(t("auto", l) for l in langs_for(language))
    return body


def build_product_question(ref: str, products: dict[str, Product], language: str) -> str:
    parts = []
    for lang in langs_for(language):
        options = " / ".join(f"\"{p.name(lang)}\"" for p in products.values())
        parts.append("\n".join([t("greeting", lang), t("ref", lang, ref=ref, product="?"), "", t("which_product", lang, options=options)]))
    body = "\n\n— — —\n\n".join(parts)
    return body + "\n\n" + " / ".join(t("auto", l) for l in langs_for(language))
