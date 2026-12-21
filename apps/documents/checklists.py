"""Checklists as versioned configuration: {claim_type: {doc_type: {label, required, ...}}}."""
import re

from apps.claims.models import ClaimType
from apps.policies.models import Product

from .models import ChecklistItem, ChecklistTemplate

_I = {"required": True, "from_relative": True, "help": ""}
DEFAULTS = {
    "death": {
        "bank_notice": {**_I, "label": "Bank ma'lumotnomasi", "from_relative": False, "order": 1},
        "death_certificate": {**_I, "label": "O'lim guvohnomasi", "order": 2,
                              "help": "FHDYo bergan guvohnomaning aniq, to'liq ko'rinadigan rasmi"},
        "medical_death_certificate": {**_I, "label": "O'lim haqida ma'lumotnoma (sababi bilan)", "order": 3,
                                      "help": "Shifoxona bergan, o'lim sababi yozilgan hujjat"},
        "passport_insured": {**_I, "label": "Marhumning pasporti", "order": 4,
                             "help": "Pasport yoki ID-kartaning ikkala tomoni"},
        "passport_applicant": {**_I, "label": "Ariza beruvchining pasporti", "order": 5,
                               "help": "Pasport yoki ID-kartaning ikkala tomoni"},
        "application": {**_I, "label": "Ariza", "order": 6, "help": "Qo'lda yozilgan yoki kompaniya shaklidagi ariza"},
    },
    "disability": {
        "bank_notice": {**_I, "label": "Bank ma'lumotnomasi", "from_relative": False, "order": 1},
        "tmek_conclusion": {**_I, "label": "TMEK xulosasi (I guruh)", "order": 2,
                            "help": "Tibbiy-mehnat ekspert komissiyasi xulosasi"},
        "passport_insured": {**_I, "label": "Sug'urtalangan shaxs pasporti", "order": 3,
                             "help": "Pasport yoki ID-kartaning ikkala tomoni"},
        "application": {**_I, "label": "Ariza", "order": 4},
        "medical_documents": {**_I, "label": "Tibbiy hujjatlar", "required": False, "order": 5},
    },
}
KEYS = {"label": str, "required": bool, "from_relative": bool, "help": str, "order": int}
LABELS = {"label": "nomi", "required": "majburiy", "from_relative": "Telegram botda ko'rinadi", "help": "izoh",
          "order": "tartibi"}


def product():
    return Product.objects.get(code="credit_life")


def read(for_product=None):
    data = {t: {} for t in ClaimType.values}
    items = ChecklistItem.objects.filter(template__product=for_product or product()).select_related("template")
    for i in items:
        data[i.template.claim_type][i.doc_type] = {k: getattr(i, k) for k in KEYS}
    return data


def validate(data):
    errors = []
    if set(data) != set(ClaimType.values):
        return [f"Da'vo turlari aynan shular bo'lishi kerak: {', '.join(ClaimType.values)}"]
    for claim_type, items in data.items():
        if not isinstance(items, dict) or not any(isinstance(i, dict) and i.get("required") for i in items.values()):
            errors.append(f"{ClaimType(claim_type).label}: kamida bitta majburiy hujjat bo'lishi kerak")
            continue
        for doc_type, item in items.items():
            if not re.fullmatch(r"[a-z][a-z0-9_]{1,48}", doc_type):
                errors.append(f"Hujjat kodi noto'g'ri: {doc_type} (kichik lotin harflari va _)")
            elif not isinstance(item, dict) or set(item) - set(KEYS):
                errors.append(f"{doc_type}: ruxsat etilgan maydonlar: {', '.join(KEYS)}")
            elif not str(item.get("label", "")).strip():
                errors.append(f"{doc_type}: nomi (label) kerak")
            elif any(k in item and type(item[k]) is not kind for k, kind in KEYS.items()):
                errors.append(f"{doc_type}: maydon turi noto'g'ri")
            elif len(item["label"]) > 200 or len(item.get("help", "")) > 500 or not 0 <= item.get("order", 0) < 1000:
                errors.append(f"{doc_type}: nomi yoki izohi juda uzun, yoki tartibi noto'g'ri")
    return errors


def apply(data, for_product=None):
    for claim_type, items in data.items():
        template, _ = ChecklistTemplate.objects.get_or_create(product=for_product or product(), claim_type=claim_type)
        ChecklistItem.objects.filter(template=template).exclude(doc_type__in=items).delete()
        for doc_type, item in items.items():
            ChecklistItem.objects.update_or_create(
                template=template, doc_type=doc_type, defaults={**_I, "order": 99, **item})


def label_for(path):
    text = ClaimType(path[0]).label if path[0] in ClaimType.values else str(path[0])
    if len(path) > 1:
        item = ChecklistItem.objects.filter(template__claim_type=path[0], doc_type=path[1]).first()
        text += f" → {item.label if item else path[1]}"
    if len(path) > 2:
        text += f" → {LABELS.get(path[2], path[2])}"
    return text


def dry_run(data):
    """Which of the last 20 closed claims would have been incomplete under the new list."""
    from apps.claims.models import Claim, Status

    out = []
    for claim in Claim.objects.filter(status=Status.CLOSED).order_by("-status_since")[:20]:
        have = set(claim.documents.filter(review_status="accepted").values_list("doc_type", flat=True))
        missing = [i.get("label", k) for k, i in data[claim.claim_type].items()
                   if i.get("required", True) and k not in have]
        if missing:
            out.append(f"{claim.code}: yetishmagan bo'lardi: {', '.join(missing)}")
    return out
