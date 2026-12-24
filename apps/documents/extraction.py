"""Suggested field values from recognised text. Plain rules, no AI; a person always confirms the result."""
import re
from decimal import Decimal

from apps.core.parsing import ParseError, parse_date, parse_decimal

A = "['‘’ʻʼ`´]?"
AMOUNT = r"\d{1,3}(?:[ .,']\d{3})+[.,]\d{2}(?!\d)|\d+[.,]\d{2}(?!\d)"
DATE = r"\d{1,2}[./]\d{1,2}[./]\d{4}"
PHONE = re.compile(r"(?<!\d)(?:\+?998[\s(-]*)?\(?(\d{2})\)?[\s-]*(\d{3})[\s-]*(\d{2})[\s-]*(\d{2})(?!\d)")
W = r"A-ZА-ЯЁЎҚҒҲ"
w = r"a-zа-яёўқғҳ'‘’ʻʼ`"
NAME = rf"(?:[{W}][{W}{w}-]+)(?:[ ]+(?:[{W}][{W}{w}-]+|o{A}g{A}li|qizi|ўғли|қизи|угли|кизи)){{1,4}}"

LABELS = {
    "full_name": rf"(?:qarz\s+oluvchi|қарз\s+олувчи|заемщик|заёмщик|mijoz|мижоз|f\.?\s?i\.?\s?(?:sh|o)\.?|"
                 rf"ф\.?\s?и\.?\s?(?:ш|о)\.?|sug{A}urtalangan(?:\s+shaxs)?|суғурталанган(?:\s+шахс)?)",
    "loan_contract_number": rf"(?:(?:kredit|кредит|qarz|қарз)\s*(?:shartnoma\w*|шартнома\w*|{A}dogovor\w*)"
                            rf"|кредитн\w+\s+договор\w*|shartnoma\s+raqami|шартнома\s+рақами|договор\w*)"
                            rf"(?:\s*(?:raqami|рақами|номер\w*))?",
    "loan_amount": r"(?:kredit|кредит)\s*(?:summasi|суммаси|miqdori|миқдори)|сумма\s+кредита",
    "principal": rf"asosiy\s+(?:qarz\w*|qarzdorlik)(?:\s+qoldi\w*{A}\w*)?|асосий\s+(?:қарз\w*)(?:\s+қолди\w*)?"
                 rf"|основно\w+\s+долг\w*",
    "interest": r"(?:hisoblangan\s+|ҳисобланган\s+|начисленн\w+\s+)?(?:foiz\w*|фоиз\w*|процент\w*)",
    "total": r"jami(?:\s+qarz\w*)?|жами(?:\s+қарз\w*)?|итого|umumiy\s+qarz\w*|умумий\s+қарз\w*|общая\s+задолж\w*",
    "birth_date": rf"tug{A}ilgan(?:\s+(?:sana\w*|yili))?|туғилган(?:\s+(?:сана\w*|йили))?|дата\s+рождения",
    "phones": r"telefon\w*|телефон\w*|тел\.?|tel\.?",
}


def _value(text, field, pattern):
    """First value that follows the field's label on the same or the next line."""
    m = re.search(rf"(?<![\w]){'(?:' + LABELS[field] + ')'}[^\n\d]{{0,40}}?[:\-–—№\s]*\n?\s*({pattern})", text, re.I)
    return m.group(1).strip() if m else None


def _name_after(text, field):
    m = re.search(rf"(?i:(?<!\w)(?:{LABELS[field]}))[ \t]*[:\-–—]*[ \t]*\n?[ \t]*({NAME})", text)
    return re.sub(r"\s+", " ", m.group(1)) if m else None


def phones_in(text):
    out = []
    for m in PHONE.finditer(text):
        number = "+998" + "".join(m.groups())
        if m.group(1) in {"33", "50", "55", "61", "62", "65", "66", "67", "69", "70", "71", "73", "74", "75", "76",
                          "77", "78", "79", "88", "90", "91", "93", "94", "95", "97", "98", "99", "20"} \
                and number not in out:
            out.append(number)
    return out


def _confidence(b):
    """Amounts that add up are almost surely read correctly."""
    p, i, t = (Decimal(b[k]) if b.get(k) else None for k in ("principal", "interest", "total"))
    if None in (p, i, t):
        amounts = 0.5
    else:
        amounts = 0.95 if abs(p + i - t) <= 1 else 0.4
    return {k: (amounts if k in ("principal", "interest", "total", "loan_amount") else 0.8 if k != "full_name" else 0.7)
            for k, v in b.items() if v}


TABLE_ROW = re.compile(
    rf"^\W*(?:\d{{1,3}}[.)\s|]+)?(?P<name>{NAME})[\s|,]+(?P<middle>[^\n]*?)[\s|№]*"
    rf"(?P<a1>{AMOUNT})[^\d\n]+(?P<a2>{AMOUNT})[^\d\n]+(?P<a3>{AMOUNT})[^\d\n]+(?P<a4>{AMOUNT})(?P<rest>[^\n]*)$",
    re.M)


def bank_notice(text: str) -> dict:
    """{borrowers: [...], notice_date, bank_name}. Handles a table with several people or one labelled letter."""
    borrowers = []
    for m in TABLE_ROW.finditer(text):
        contract = re.findall(r"[\w/-]*\d[\w/-]*", re.sub(DATE, " ", m["middle"]))
        birth = re.search(DATE, m["middle"])
        borrowers.append({
            "full_name": re.sub(r"\s+", " ", m["name"]),
            "loan_contract_number": max(contract, key=len) if contract else "",
            "birth_date": birth.group(0) if birth else "",
            "loan_amount": m["a1"], "principal": m["a2"], "interest": m["a3"], "total": m["a4"],
            "phones": phones_in(m["rest"]),
        })
    if not borrowers:
        one = {
            "full_name": _name_after(text, "full_name") or "",
            "loan_contract_number": _value(text, "loan_contract_number", r"[\w/-]*\d[\w/-]*") or "",
            "birth_date": _value(text, "birth_date", DATE) or "",
            "phones": phones_in(text),
        }
        for key in ("loan_amount", "principal", "interest", "total"):
            one[key] = _value(text, key, AMOUNT) or ""
        if one["loan_contract_number"] or (one["full_name"] and one["total"]):
            borrowers.append(one)
    for b in borrowers:
        for key in ("loan_amount", "principal", "interest", "total"):
            try:
                b[key] = str(parse_decimal(b[key])) if b[key] else ""
            except ParseError:
                b[key] = ""
        b["birth_date"] = _iso(b["birth_date"])
        b["confidence"] = _confidence(b)
    # a phone list below a one-row table belongs to that borrower
    if len(borrowers) == 1 and not borrowers[0]["phones"]:
        borrowers[0]["phones"] = phones_in(text)
    head = text[:600]
    date = re.search(rf"(?<!\d){DATE}(?!\d)", head) or re.search(rf"(?<!\d){DATE}(?!\d)", text)
    bank = re.search(rf"[«\"“][^»\"”\n]{{2,60}}[»\"”]\s*(?:АТБ|АЖ|ATB|AJ|АТИБ|XATB)?|[{W}][\w&. -]{{1,40}}?\s*(?:Bank|"
                     rf"БАНК|Банк|BANK)(?:\s+(?:АТБ|ATB|AJ|АЖ))?", head)
    return {"borrowers": borrowers, "notice_date": _iso(date.group(0)) if date else "",
            "bank_name": bank.group(0).strip() if bank else ""}


def _iso(text):
    try:
        return parse_date(text.replace("/", ".")).isoformat() if text else ""
    except ParseError:
        return ""


def death_certificate(text: str) -> dict:
    """Certificate number, dates and name when they are readable."""
    out = {}
    number = re.search(r"\b([IVX1l]{1,4}\s?[-–]\s?[A-ZА-ЯҚҒҲЎ]{2})\s*(?:№|N|No|Nº)?\s*(\d{6,7})\b", text)
    if number:
        series = re.sub(r"[1l]", "I", number.group(1).replace(" ", "").replace("–", "-"))
        out["death_certificate_number"] = f"{series} № {number.group(2)}"
    for key, label in (
        ("event_date", rf"(?:vafot\s+etgan|o{A}lgan|вафот\s+этган|ўлган|дата\s+смерти)[^\n\d]{{0,30}}"),
        ("registry_act_date", r"(?:dalolatnoma|далолатнома|запись\s+акта)[^\n]{0,60}?"),
        ("death_certificate_date",
         r"(?:berilgan\s+(?:sana|vaqt)\w*|берилган\s+(?:сана|вақт)\w*|дата\s+выдачи)[^\n\d]{0,30}"),
    ):
        m = re.search(rf"(?i:{label})[:\s]*({DATE})", text)
        if m and _iso(m.group(1)):
            out[key] = _iso(m.group(1))
    name = re.search(rf"(?i:fuqaro|фуқаро|гражданин(?:ка)?|f\.i\.sh\.?|ф\.и\.ш\.?)[ \t:]*\n?[ \t]*({NAME})", text)
    if name:
        out["certificate_full_name"] = re.sub(r"\s+", " ", name.group(1))
    return out


def extract(doc_type: str, text: str) -> dict:
    if not text:
        return {}
    if doc_type == "death_certificate":
        return {"facts": death_certificate(text)}
    if doc_type in ("bank_notice", ""):
        notice = bank_notice(text)
        return notice if notice["borrowers"] or doc_type else {}
    return {}
