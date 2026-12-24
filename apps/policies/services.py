from django.db.models import Q

from apps.core.text import name_key, search_key

from .models import Policy


def search_policies(text: str):
    policies = Policy.objects.select_related("beneficiary", "product")
    for word in search_key(text).split():
        policies = policies.filter(search__contains=word)
    return policies


def match_policy(loan_contract_number="", full_name="", birth_date=None):
    """-> (policy or None, how it was found). Never guesses between several candidates."""
    if loan_contract_number:
        found = list(Policy.objects.filter(loan_contract_number__iexact=loan_contract_number.strip())[:2])
        if len(found) == 1:
            return found[0], "kredit shartnomasi raqami bo'yicha"
    if full_name:
        candidates = Policy.objects.filter(name_key=name_key(full_name))
        if birth_date:
            candidates = candidates.filter(Q(insured_birth_date=birth_date))
        found = list(candidates[:2])
        if len(found) == 1:
            how = "F.I.Sh. va tug'ilgan sana bo'yicha" if birth_date else "faqat F.I.Sh. bo'yicha, tekshiring"
            return found[0], how
    return None, ""
