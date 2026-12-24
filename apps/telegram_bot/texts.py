"""Bot texts. The company can edit them; {placeholders} are replaced when a message is sent."""
import re

from .models import MessageTemplate

# code -> (title, default text, allowed placeholders)
TEMPLATES = {
    "greeting": (
        "Salomlashish",
        "Assalomu alaykum! Bu {company} sug'urta kompaniyasining boti.\n\n"
        "Yaqiningiz bo'yicha chuqur ta'ziya bildiramiz. {claim_code} raqamli murojaat uchun hujjatlarni shu yerda "
        "qabul qilamiz.\n\nDavom etish uchun pastdagi tugma orqali telefon raqamingizni yuboring.",
        {"company", "claim_code"}),
    "greeting_disability": (
        "Salomlashish (nogironlik)",
        "Assalomu alaykum! Bu {company} sug'urta kompaniyasining boti.\n\n{claim_code} raqamli murojaat uchun "
        "hujjatlarni shu yerda qabul qilamiz.\n\nDavom etish uchun pastdagi tugma orqali telefon raqamingizni "
        "yuboring.",
        {"company", "claim_code"}),
    "docs_request": (
        "Hujjatlar ro'yxati",
        "{claim_code} murojaati uchun hujjatlar:\n\n{checklist}\n\nYubormoqchi bo'lgan hujjatni tanlang.",
        {"company", "claim_code", "checklist"}),
    "ask_file": (
        "Fayl so'rash",
        "«{document}» rasmini yoki PDF faylini yuboring. {help}\n\nBir nechta rasm yuborishingiz mumkin.",
        {"document", "help"}),
    "received": ("Hujjat qabul qilindi", "Qabul qilindi: {document}. Mutaxassisimiz tekshiradi.", {"document"}),
    "all_received": (
        "Hamma hujjat keldi",
        "Rahmat! {claim_code} bo'yicha hamma hujjatlar keldi. Tekshiruv natijasini shu yerda xabar qilamiz.",
        {"company", "claim_code"}),
    "reminder": (
        "Eslatma",
        "Assalomu alaykum! {claim_code} murojaati bo'yicha quyidagi hujjatlar hali kelmadi:\n\n{missing}\n\n"
        "Ularni shu botga yuborishingiz mumkin. Boshlash uchun /start ni bosing.",
        {"company", "claim_code", "missing"}),
    "doc_rejected": (
        "Hujjat qaytarildi",
        "«{document}» hujjatini qayta yuborishingizni so'raymiz.\nSababi: {reason}\n\nBoshlash uchun /start ni bosing.",
        {"document", "reason", "claim_code"}),
    "status_under_review": (
        "Holat: ko'rib chiqilmoqda",
        "{claim_code}: hujjatlaringiz to'liq qabul qilindi va ko'rib chiqilmoqda.", {"company", "claim_code"}),
    "status_approved": (
        "Holat: tasdiqlandi",
        "{claim_code}: sug'urta to'lovi haqida ijobiy qaror qabul qilindi. To'lov bankka o'tkaziladi.",
        {"company", "claim_code"}),
    "status_rejected": (
        "Holat: rad etildi",
        "{claim_code}: murojaatingiz bo'yicha qaror qabul qilindi. Tafsilotlar uchun mutaxassisimiz siz bilan "
        "bog'lanadi.", {"company", "claim_code"}),
    "status_paid": (
        "Holat: to'landi", "{claim_code}: sug'urta to'lovi bankka o'tkazildi.", {"company", "claim_code"}),
}


def template(code) -> str:
    row = MessageTemplate.objects.filter(code=code).first()
    return row.text if row else TEMPLATES[code][1]


def render(code, **values) -> str:
    """Plain replacement: braces inside values are never interpreted."""
    parts = re.split(r"(\{[a-z_]+\})", template(code))
    text = "".join(str(values.get(p[1:-1], "")) if re.fullmatch(r"\{[a-z_]+\}", p) else p for p in parts)
    return text.strip()[:4000]


def read():
    return {code: template(code) for code in TEMPLATES}


def validate(data):
    errors = []
    if set(data) != set(TEMPLATES):
        errors.append(f"Xabar kodlari o'zgartirilmaydi. Mavjud kodlar: {', '.join(TEMPLATES)}")
    for code, text in data.items():
        if code not in TEMPLATES:
            continue
        title, _, allowed = TEMPLATES[code]
        if not isinstance(text, str) or not text.strip() or len(text) > 3000:
            errors.append(f"{title}: matn 1 dan 3000 belgigacha bo'lishi kerak")
            continue
        unknown = set(re.findall(r"\{([^{}]*)\}", text)) - allowed
        if unknown:
            errors.append(f"{title}: noma'lum o'rinbosar: {', '.join(sorted(unknown))}")
    return errors


def apply(data):
    for code, text in data.items():
        MessageTemplate.objects.update_or_create(code=code, defaults={"text": text.replace("\r\n", "\n")})
