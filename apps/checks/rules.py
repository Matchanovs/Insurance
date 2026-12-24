"""All checks of SPEC §6. Deterministic: the same facts always give the same result."""
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal

from apps.claims.fields import BY_KEY, fields_for
from apps.core.parsing import format_date, format_money
from apps.core.text import name_key
from apps.policies.models import bank_key

from .models import Severity


@dataclass
class Data:
    """Everything a rule may look at, collected once."""

    claim: object
    facts: dict
    unconfirmed: list
    loans: list
    payout: dict
    missing_documents: list
    policy_name: str
    policy_bank: str
    contract_date: object
    protocol_text: str | None
    ticks: set


@dataclass
class Finding:
    message: str
    details: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Rule:
    code: str
    title: str
    check: Callable
    severity: str
    enabled: bool = True
    params: dict = field(default_factory=dict)
    param_labels: dict = field(default_factory=dict)
    types: tuple = ("death", "disability")


RULES: dict[str, Rule] = {}


def rule(code, title, severity, **options):
    def decorator(fn):
        RULES[code] = Rule(code, title, fn, severity, **options)
        return fn

    return decorator


def need(facts, *keys):
    """A check without its data must not pass silently."""
    empty = [BY_KEY[k].label for k in keys if not facts.get(k)]
    return Finding(f"Tekshirib bo'lmadi, kiritilmagan: {', '.join(empty)}", {"missing": empty}) if empty else None


@rule("EVENT_IN_POLICY_PERIOD", "Hodisa sug'urta davri ichida", Severity.BLOCKING)
def event_in_period(d, params):
    f = d.facts
    if missing := need(f, "event_date", "period_start", "period_end"):
        return missing
    if not f["period_start"] <= f["event_date"] <= f["period_end"]:
        return Finding(
            f"Hodisa sanasi {format_date(f['event_date'])} sug'urta davridan tashqarida "
            f"({format_date(f['period_start'])} – {format_date(f['period_end'])}).",
            {"event_date": f["event_date"].isoformat()})


@rule("WAITING_PERIOD", "Kutish davri tugagan", Severity.WARNING, enabled=False, params={"days": 30},
      param_labels={"days": "Kutish davri (kun)"})
def waiting_period(d, params):
    f = d.facts
    if missing := need(f, "event_date", "contract_date"):
        return missing
    days = (f["event_date"] - f["contract_date"]).days
    if days < params["days"]:
        return Finding(f"Hodisa shartnomadan {days} kun keyin yuz bergan, kutish davri {params['days']} kun.",
                       {"days": days})


@rule("DEBT_SUM_MATCHES", "Bank jami = asosiy qarz + foiz", Severity.WARNING)
def debt_sum(d, params):
    if not d.loans:
        return Finding("Qarz ma'lumotlari kiritilmagan.")
    lines, details = [], {}
    for loan in d.loans:
        if loan.difference:
            tiyin = int(loan.difference * 100)
            details[loan.loan_contract_number] = tiyin
            side = "ko'p" if tiyin > 0 else "kam"
            lines.append(
                f"{loan.loan_contract_number}: bank ko'rsatgan jami {format_money(loan.total_stated)}, hisoblangan "
                f"{format_money(loan.total_computed)}. Farq {format_money(abs(loan.difference))} so'm "
                f"({abs(tiyin)} tiyin {side}).")
    if lines:
        return Finding(" ".join(lines), {"difference_tiyin": details})


@rule("PAYOUT_CAP", "Qarz sug'urta pulidan oshmaydi", Severity.WARNING)
def payout_cap(d, params):
    p = d.payout
    if p["amount"] is None:
        return Finding("To'lovni hisoblab bo'lmadi: qarz yoki sug'urta puli kiritilmagan.")
    if p["capped"]:
        return Finding(
            f"Qarz {format_money(p['debt'])} so'm sug'urta puli {format_money(p['sum_insured'])} so'mdan katta. "
            f"To'lov sug'urta puli miqdorida bo'ladi.",
            {"debt": str(p["debt"]), "sum_insured": str(p["sum_insured"])})
    if p["amount"] <= Decimal(0):
        return Finding("To'lov summasi nol.")


@rule("REGISTRY_DATE_CONSISTENT", "FHDYo sanalari mantiqiy", Severity.WARNING, types=("death",))
def registry_dates(d, params):
    f = d.facts
    if missing := need(f, "event_date", "registry_act_date", "death_certificate_date"):
        return missing
    event, act, issued = f["event_date"], f["registry_act_date"], f["death_certificate_date"]
    problems = []
    if act < event:
        problems.append(f"dalolatnoma yozuvi ({format_date(act)}) o'lim sanasidan ({format_date(event)}) oldin")
    elif act.year != event.year:
        problems.append(f"dalolatnoma yozuvi ({format_date(act)}) va o'lim ({format_date(event)}) yili har xil")
    if issued < act:
        problems.append(f"guvohnoma ({format_date(issued)}) dalolatnoma yozuvidan ({format_date(act)}) oldin berilgan")
    if problems:
        text = "; ".join(problems)
        return Finding(text[0].upper() + text[1:] + ".", {"problems": problems})


@rule("APPLICATION_AFTER_EVENT", "Ariza hodisadan keyin berilgan", Severity.BLOCKING)
def application_date(d, params):
    f = d.facts
    if missing := need(f, "event_date", "application_date"):
        return missing
    if f["application_date"] < f["event_date"]:
        return Finding(f"Ariza sanasi {format_date(f['application_date'])} hodisa sanasidan "
                       f"{format_date(f['event_date'])} oldin.")


@rule("BENEFICIARY_MATCHES", "Bank polisdagi naf oluvchi bilan bir xil", Severity.BLOCKING)
def beneficiary(d, params):
    if missing := need(d.facts, "notice_bank_name"):
        return missing
    if not d.policy_bank:
        return Finding("Polisda naf oluvchi bank ko'rsatilmagan.")
    if bank_key(d.facts["notice_bank_name"]) != bank_key(d.policy_bank):
        return Finding(f"Ma'lumotnomada {d.facts['notice_bank_name']}, polisda {d.policy_bank}.",
                       {"notice": d.facts["notice_bank_name"], "policy": d.policy_bank})


def same_person(a, b) -> bool:
    a, b = name_key(a).split(), name_key(b).split()
    if sorted(a) == sorted(b):
        return True
    short, long = sorted((a, b), key=len)
    # one document without the patronymic; surname and first name must still both match
    return len(short) == 2 and len(long) >= 3 and set(short) <= set(long)


@rule("NAME_MATCHES", "Ism-sharif hujjatlarda bir xil", Severity.WARNING)
def names(d, params):
    keys = ["insured_full_name"] + (["certificate_full_name"] if d.claim.claim_type == "death" else [])
    if missing := need(d.facts, *keys):
        return missing
    different = [f"{BY_KEY[k].label}: {d.facts[k]}" for k in keys if not same_person(d.facts[k], d.policy_name)]
    if different:
        return Finding(f"Polisda {d.policy_name}, farqli: {'; '.join(different)}.", {"different": different})


@rule("DISABILITY_GROUP_I", "Nogironlik I guruh", Severity.BLOCKING, types=("disability",))
def disability_group(d, params):
    if missing := need(d.facts, "disability_group"):
        return missing
    if d.facts["disability_group"] != "I":
        return Finding(f"TMEK xulosasi {d.facts['disability_group']} guruh, sug'urta faqat I guruhni qoplaydi.")


@rule("DOCS_COMPLETE", "Majburiy hujjatlar qabul qilingan", Severity.BLOCKING)
def docs_complete(d, params):
    if d.missing_documents:
        return Finding(f"Yetishmaydi: {', '.join(d.missing_documents)}.", {"missing": d.missing_documents})


@rule("FACTS_CONFIRMED", "Bayonnoma maydonlari to'ldirilgan va tasdiqlangan", Severity.BLOCKING)
def facts_confirmed(d, params):
    empty = [f.label for f in fields_for(d.claim.claim_type) if f.required and not d.facts.get(f.key)]
    waiting = [f"qarz {x.loan_contract_number}" for x in d.loans if not x.confirmed]
    parts = []
    if empty:
        parts.append(f"To'ldirilmagan: {', '.join(empty)}.")
    if d.unconfirmed or waiting:
        parts.append(f"Tasdiqlanmagan: {', '.join(d.unconfirmed + waiting)}.")
    if parts:
        return Finding(" ".join(parts), {"empty": empty, "unconfirmed": d.unconfirmed + waiting})


@rule("EXCLUSIONS_REVIEWED", "Istisnolar ko'rib chiqilgan", Severity.WARNING,
      params={"items": ["Sug'urta kutish davri qo'llanmaydi", "Shartnomagacha aniqlangan kasallik aloqador emas",
                        "O'z joniga qasd qilish holati emas"]},
      param_labels={"items": "Istisnolar ro'yxati"})
def exclusions(d, params):
    left = [i for i in params["items"] if i not in d.ticks]
    if left:
        return Finding(f"Belgilanmagan istisnolar: {'; '.join(left)}.", {"left": left})


@rule("TEXT_QUOTES_BALANCED", "Bayonnomada qo'shtirnoqlar yopilgan", Severity.WARNING)
def quotes(d, params):
    if d.protocol_text is None:
        return Finding("Bayonnoma loyihasi hali tayyorlanmagan.")
    bad = unbalanced_quotes(d.protocol_text)
    if bad:
        return Finding(f"Qo'shtirnoq yopilmagan: {' / '.join(bad[:3])}", {"places": bad[:10]})


def unbalanced_quotes(text) -> list[str]:
    """Paragraphs in which « » or “ ” or " do not pair up."""
    bad = []
    for line in text.splitlines():
        depth, ok = 0, line.count('"') % 2 == 0
        for ch in line:
            depth += (ch in "«“„") - (ch in "»”")
            ok = ok and depth >= 0
        if not ok or depth:
            bad.append(line.strip()[:120])
    return bad


