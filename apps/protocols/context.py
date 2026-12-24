"""Values for the protocol template (SPEC §7). Everything comes from confirmed facts or configuration."""
from decimal import Decimal

from apps.claims.models import LoanDebt
from apps.claims.services import facts_of, payout
from apps.core.parsing import format_date
from apps.tenants.context import require_tenant

from .amount_words import amount_in_words, format_number

DATES = ("protocol_date", "insured_birth_date", "event_date", "application_date", "contract_date", "period_start",
         "period_end", "premium_paid_date", "registry_act_date", "death_certificate_date", "bank_notice_date",
         "tmek_date")
TEXTS = ("insured_full_name", "cause_text", "applicant_full_name", "applicant_relation", "insured_address",
         "contract_number", "policy_number", "registry_office", "death_certificate_number", "beneficiary_name",
         "meeting_time", "tmek_office", "tmek_number", "disability_group")

# Values an administrator enters once, with the place to enter them. An empty one would leave a gap in the protocol.
CONFIGURED = {
    "city": "shahar (Kompaniya ma'lumotlari)", "meeting_address": "yig'ilish manzili (Kompaniya ma'lumotlari)",
    "rules_title": "qoidalar nomi (Mahsulotlar)", "rules_approved_date": "qoidalar tasdiqlangan sana (Mahsulotlar)",
    "offer_approved_date": "oferta tasdiqlangan sana (Mahsulotlar)",
    "rules_event_clause": "hodisa bandi (Mahsulotlar)", "rules_exclusion_clause": "istisnolar bandi (Mahsulotlar)",
    "rules_payout_clause": "to'lov bandi (Mahsulotlar)", "offer_payout_clause": "oferta to'lov bandi (Mahsulotlar)",
    "secretary_short_name": "qo'mita kotibi (Sug'urta qo'mitasi)",
    "finance_director_short_name": "moliya direktori (Sug'urta qo'mitasi)",
    "chief_accountant_short_name": "bosh buxgalter (Sug'urta qo'mitasi)",
    "control_person_short_name": "ijro nazoratchisi (Sug'urta qo'mitasi)",
}


def build_context(claim, protocol_number: str) -> dict:
    from apps.committee.services import config_for

    tenant, product, facts = require_tenant(), claim.product, facts_of(claim)
    c = {k: format_date(facts.get(k)) for k in DATES}
    c.update({k: facts.get(k) or "" for k in TEXTS})
    c.update(
        company_name=tenant.legal_name_cyrillic or tenant.name, city=tenant.city_cyrillic,
        meeting_address=tenant.address_cyrillic, protocol_number=protocol_number,
        product_name=product.name_cyrillic or product.name, rules_title=product.rules_title,
        rules_approved_date=format_date(product.rules_approved_date),
        offer_approved_date=format_date(product.offer_approved_date),
        rules_event_clause=product.clause("disability_event_clause" if claim.claim_type == "disability"
                                          else "event_clause"),
        rules_exclusion_clause=product.clause("exclusion_clause"), rules_payout_clause=product.clause("payout_clause"),
        offer_payout_clause=product.clause("offer_payout_clause"),
        sum_insured_text=_words(facts.get("sum_insured")), premium_text=_words(facts.get("premium")),
        payout_text=_words(payout(claim)["amount"]),
        rejection_reason=claim.rejection_reason,
    )
    loans = list(LoanDebt.objects.filter(claim=claim))
    c["loans"] = [{
        "n": i, "insured_full_name": c["insured_full_name"], "loan_contract_number": x.loan_contract_number,
        "loan_amount": format_number(x.loan_amount), "principal": format_number(x.principal_balance),
        "interest": format_number(x.interest), "total": format_number(x.total_stated),
    } for i, x in enumerate(loans, 1)]
    c["loans_total"] = {key: format_number(sum((getattr(x, attr) for x in loans), Decimal(0))) for key, attr in (
        ("loan_amount", "loan_amount"), ("principal", "principal_balance"), ("interest", "interest"),
        ("total", "total_stated"))}
    committee = config_for(product)
    c["committee"] = committee.for_protocol() if committee else []
    secretary = next((m["short_name"] for m in c["committee"] if m["role"] == "secretary"), "")
    c["secretary_short_name"] = secretary
    for key in ("finance_director_short_name", "chief_accountant_short_name", "control_person_short_name"):
        c[key] = getattr(committee, key) if committee else ""
    return c


def _words(amount):
    return amount_in_words(amount) if amount is not None else ""


SAMPLE = {
    **{k: "01.01.2026" for k in DATES}, **{k: "намуна" for k in TEXTS},
    **{k: "намуна" for k in (
        "company_name", "city", "meeting_address", "protocol_number", "product_name", "rules_title",
        "rules_approved_date", "offer_approved_date", "rules_event_clause", "rules_exclusion_clause",
        "rules_payout_clause", "offer_payout_clause", "sum_insured_text", "premium_text", "payout_text",
        "rejection_reason", "secretary_short_name", "finance_director_short_name", "chief_accountant_short_name",
        "control_person_short_name")},
    "loans": [{k: "намуна" for k in ("n", "insured_full_name", "loan_contract_number", "loan_amount", "principal",
                                     "interest", "total")}],
    "loans_total": {k: "намуна" for k in ("loan_amount", "principal", "interest", "total")},
    "committee": [{k: "намуна" for k in ("role", "role_label", "short_name", "position")}],
}
