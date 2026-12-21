"""Protocol fields (SPEC §7): label, type, which claim types use them, and which are required."""
from dataclasses import dataclass


@dataclass(frozen=True)
class FactField:
    key: str
    label: str
    kind: str  # text, long, date, money, time, choice
    group: str
    types: tuple = ("death", "disability")
    required: bool = True
    choices: tuple = ()


D = ("death",)
N = ("disability",)
FIELDS = [
    FactField("insured_full_name", "Sug'urtalangan F.I.Sh. (kirillcha)", "text", "Sug'urtalangan shaxs"),
    FactField("insured_birth_date", "Tug'ilgan sanasi", "date", "Sug'urtalangan shaxs"),
    FactField("insured_address", "Yashash manzili (kirillcha)", "text", "Sug'urtalangan shaxs"),
    FactField("event_date", "Hodisa sanasi", "date", "Hodisa"),
    FactField("cause_text", "Sababi (kirillcha)", "long", "Hodisa"),
    FactField("certificate_full_name", "Guvohnomadagi F.I.Sh.", "text", "Hodisa", D),
    FactField("registry_office", "FHDYo bo'limi (kirillcha)", "text", "Hodisa", D),
    FactField("registry_act_date", "Dalolatnoma yozuvi sanasi", "date", "Hodisa", D),
    FactField("death_certificate_number", "O'lim guvohnomasi raqami", "text", "Hodisa", D),
    FactField("death_certificate_date", "O'lim guvohnomasi sanasi", "date", "Hodisa", D),
    FactField("tmek_office", "TMEK nomi (kirillcha)", "text", "Hodisa", N),
    FactField("tmek_number", "TMEK xulosasi raqami", "text", "Hodisa", N),
    FactField("tmek_date", "TMEK xulosasi sanasi", "date", "Hodisa", N),
    FactField("disability_group", "Nogironlik guruhi", "choice", "Hodisa", N, True,
              (("I", "I guruh"), ("II", "II guruh"), ("III", "III guruh"))),
    FactField("applicant_full_name", "Ariza beruvchi F.I.Sh. (kirillcha)", "text", "Ariza"),
    FactField("applicant_relation", "Qarindoshligi (kirillcha)", "text", "Ariza", D),
    FactField("application_date", "Ariza sanasi", "date", "Ariza"),
    FactField("contract_number", "Sug'urta shartnomasi raqami", "text", "Polis"),
    FactField("contract_date", "Shartnoma sanasi", "date", "Polis"),
    FactField("policy_number", "Polis raqami", "text", "Polis"),
    FactField("period_start", "Davr boshi", "date", "Polis"),
    FactField("period_end", "Davr oxiri", "date", "Polis"),
    FactField("sum_insured", "Sug'urta puli", "money", "Polis"),
    FactField("premium", "Sug'urta mukofoti", "money", "Polis"),
    FactField("premium_paid_date", "Mukofot to'langan sana", "date", "Polis"),
    FactField("beneficiary_name", "Naf oluvchi bank (kirillcha)", "text", "Bank"),
    FactField("notice_bank_name", "Ma'lumotnomadagi bank nomi", "text", "Bank"),
    FactField("bank_notice_date", "Bank ma'lumotnomasi sanasi", "date", "Bank"),
    FactField("protocol_date", "Qo'mita yig'ilishi sanasi", "date", "Yig'ilish"),
    FactField("meeting_time", "Yig'ilish vaqti", "time", "Yig'ilish"),
]
BY_KEY = {f.key: f for f in FIELDS}


def fields_for(claim_type):
    return [f for f in FIELDS if claim_type in f.types]


def to_python(field: FactField, value: str):
    from apps.core.parsing import parse_date, parse_decimal

    if not value:
        return None
    if field.kind == "date":
        return parse_date(value)
    if field.kind == "money":
        return parse_decimal(value)
    return value


def to_text(value) -> str:
    if value is None:
        return ""
    return value.isoformat() if hasattr(value, "isoformat") else str(value)
