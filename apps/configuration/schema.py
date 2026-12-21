"""Tenant settings: defaults and validation in one place."""
from dataclasses import dataclass

from apps.tenants.context import require_tenant


@dataclass(frozen=True)
class Setting:
    key: str
    label: str
    default: object
    kind: type
    help: str = ""
    minimum: int | None = None
    maximum: int | None = None


SETTINGS = [
    Setting("sla_under_review_days", "Ko'rib chiqish muddati (ish kuni)", 5, int, minimum=1, maximum=60),
    Setting("sla_committee_days", "Qo'mita muddati (ish kuni)", 3, int, minimum=1, maximum=60),
    Setting("auto_reminder", "Avtomatik eslatma yuborish", True, bool,
            "Hujjat yetishmayotgan bo'lsa, Telegram orqali"),
    Setting("reminder_days", "Eslatma oralig'i (kun)", 3, int, minimum=1, maximum=30),
    Setting("protocol_number_format", "Bayonnoma raqami shakli", "ALI-01/0077/{seq}", str,
            "{seq} o'rniga tartib raqami qo'yiladi"),
    Setting("protocol_start_number", "Bayonnoma raqami shundan boshlansin", 1, int,
            "Raqam faqat oldinga siljiydi, orqaga qaytmaydi", minimum=1, maximum=999_999),
    Setting("mcp_mask_personal_data", "AI yordamchidan shaxsiy ma'lumotlarni yashirish", True, bool,
            "Ismlar bosh harfga, PINFL va pasport yashiriladi, manzildan faqat hudud qoladi"),
]
BY_KEY = {s.key: s for s in SETTINGS}


def get_setting(key):
    return require_tenant().settings.get(key, BY_KEY[key].default)


def all_settings():
    return {s.key: get_setting(s.key) for s in SETTINGS}


def validate_settings(data: dict) -> list[str]:
    errors = []
    for key, value in data.items():
        s = BY_KEY.get(key)
        if s is None:
            errors.append(f"Noma'lum sozlama: {key}")
        elif type(value) is not s.kind:
            errors.append(f"{s.label}: qiymat turi noto'g'ri")
        elif s.minimum is not None and not (s.minimum <= value <= s.maximum):
            errors.append(f"{s.label}: {s.minimum} dan {s.maximum} gacha bo'lishi kerak")
        elif key == "protocol_number_format" and (value.count("{seq}") != 1 or len(value) > 60
                                                  or "{" in value.replace("{seq}", "")):
            errors.append("Bayonnoma raqami shaklida bitta {seq} bo'lishi kerak")
    return errors
