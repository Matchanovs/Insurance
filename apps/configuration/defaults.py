"""What a new company starts with. Every part can be changed later in Sozlamalar."""
from apps.claims.models import ClaimType


def install_defaults():
    """Safe to run again: only adds what is missing."""
    from apps.documents import checklists
    from apps.documents.models import ChecklistTemplate
    from apps.policies.models import DEFAULT_CLAUSES, Product
    from apps.protocols.default_template import approval_template
    from apps.protocols.models import ProtocolTemplate
    from apps.protocols.services import add_template

    product, _ = Product.objects.get_or_create(code="credit_life", defaults={
        "name": "Kredit oluvchilar hayoti sug'urtasi", "name_cyrillic": "Кредит олувчилар ҳаёти суғуртаси",
        "rules_title": "Ҳаётни суғурта қилиш қоидалари", "clauses": DEFAULT_CLAUSES})
    if not ChecklistTemplate.objects.filter(product=product).exists():
        checklists.apply(checklists.DEFAULTS, product)
    for claim_type in ClaimType.values:
        if not ProtocolTemplate.objects.filter(product=product, claim_type=claim_type, decision="approve").exists():
            add_template(product, claim_type, "approve", approval_template(claim_type),
                         "Boshlang'ich shablon. O'zingiznikiga almashtiring", system=True)
