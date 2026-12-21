"""Builders shared by the phase tests. They call the same services as the web pages."""
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile

from apps.checks import services as checks
from apps.claims import services as claims
from apps.claims.models import LoanDebt
from apps.committee import services as committee
from apps.committee.models import CommitteeConfig, CommitteeMember
from apps.documents import services as documents
from apps.events.services import process_one
from apps.policies.models import Bank, Policy, Product
from apps.protocols import services as protocols

FAKE = Path(__file__).resolve().parents[1] / "samples" / "fake"
D = Decimal
FACTS = {
    "insured_full_name": "Каримов Алишер Ботирович", "insured_birth_date": date(1978, 5, 12),
    "insured_address": "Тошкент шаҳри, Намуна тумани, Боғ кўчаси, 7-уй", "event_date": date(2026, 3, 1),
    "cause_text": "ўткир юрак етишмовчилиги", "certificate_full_name": "Каримов Алишер Ботирович",
    "registry_office": "Намуна тумани ФҲДЁ бўлими", "registry_act_date": date(2026, 3, 3),
    "death_certificate_number": "I-TN № 0123456", "death_certificate_date": date(2026, 3, 3),
    "applicant_full_name": "Каримова Лола Собировна", "applicant_relation": "турмуш ўртоғи",
    "application_date": date(2026, 3, 16), "contract_number": "HS-2025/118", "contract_date": date(2025, 6, 10),
    "policy_number": "NM 0010001", "period_start": date(2025, 6, 10), "period_end": date(2026, 6, 9),
    "sum_insured": D("5000000.00"), "premium": D("25000.50"), "premium_paid_date": date(2025, 6, 10),
    "beneficiary_name": "«Намуна Банк» АТБ", "notice_bank_name": "«Namuna Bank» ATB",
    "bank_notice_date": date(2026, 3, 15), "protocol_date": date(2026, 4, 2), "meeting_time": "15:00",
    "tmek_office": "Намуна туманлараро ТМЭК", "tmek_number": "77", "tmek_date": date(2026, 3, 1),
    "disability_group": "I",
}
LOAN = {"loan_contract_number": "KR-884512", "loan_amount": D("5000000"), "principal_balance": D("2000000"),
        "interest": D("24124.19"), "total_stated": D("2024124.19")}


def fake(name):
    return (FAKE / name).read_bytes()


def image(n=0):
    """A small valid PNG; every n gives a different file."""
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (60, 40), (n % 256, n // 256, 99)).save(out, "PNG")
    return out.getvalue()


def upload_file(name="rasm.png", data=None):
    return SimpleUploadedFile(name, data or image())


def drain(limit=200):
    """What the worker does with the outbox."""
    for _ in range(limit):
        if not process_one():
            return
    raise AssertionError("the outbox never becomes empty")


def make_policy(world, **changes):
    with world.as_user(world.specialist):
        bank, _ = Bank.objects.get_or_create(name="«Namuna Bank» ATB")
        values = {
            "product": Product.objects.get(code="credit_life"), "policy_number": "NM 0010001",
            "contract_number": "HS-2025/118", "contract_date": date(2025, 6, 10), "period_start": date(2025, 6, 10),
            "period_end": date(2026, 6, 9), "insured_full_name": "Karimov Alisher Botirovich",
            "insured_birth_date": date(1978, 5, 12), "insured_pinfl": "31205780000001", "sum_insured": D("5000000"),
            "premium": D("25000.50"), "premium_paid_date": date(2025, 6, 10), "beneficiary": bank,
            "loan_contract_number": "KR-884512", **changes}
        return Policy.objects.create(**values)


def make_claim(world, claim_type="death", policy=None, **applicant):
    policy = policy or make_policy(world)
    with world.as_user(world.specialist):
        return claims.create_claim(policy, claim_type, **applicant)


def accept_documents(world, claim, skip=()):
    with world.as_user(world.specialist):
        for i, item in enumerate(documents.checklist_items(claim)):
            if item.required and item.doc_type not in skip:
                doc = documents.upload(claim, image(i), f"{item.doc_type}.png", item.doc_type)
                documents.review(doc.pk, True)
        claim.refresh_from_db()
    return claim


def fill_facts(world, claim, loans=(LOAN,), confirm=True, **changes):
    values = {**FACTS, **changes}
    with world.as_user(world.specialist):
        claims.save_facts(claim, values, set(values) if confirm else set())
        LoanDebt.objects.filter(claim=claim).delete()
        for loan in loans:
            claims.save_loan(claim, LoanDebt(**loan))
        claim.refresh_from_db()
    return claim


def tick_all(world, claim):
    with world.as_user(world.specialist):
        items = checks.config()["EXCLUSIONS_REVIEWED"]["params"]["items"]
        checks.tick_exclusions(claim, items)


def set_committee(world, chair=None, secretary=None, **required):
    with world.as_user(world.admin):
        config, _ = CommitteeConfig.objects.update_or_create(
            product=Product.objects.get(code="credit_life"), defaults={
                "finance_director_short_name": "Б.Молиев", "chief_accountant_short_name": "Ҳ.Ҳисобчиев",
                "control_person_short_name": "Н.Назоратов"})
        for order, (user, role) in enumerate(((chair or world.member, "chair"),
                                              (secretary or world.secretary, "secretary")), 1):
            CommitteeMember.objects.get_or_create(config=config, user=user, defaults={"role": role, "order": order})
        return config


def under_review(world, claim_type="death", **facts):
    """A claim with everything filled in, ready to be sent to the committee."""
    claim = make_claim(world, claim_type, applicant_name="Karimova Lola Sobirovna",
                       applicant_phone="+998 90 123 45 67", applicant_relation="turmush o'rtog'i")
    accept_documents(world, claim)
    fill_facts(world, claim, **facts)
    tick_all(world, claim)
    set_committee(world)
    with world.as_user(world.specialist):
        protocols.make_draft(claim)
        checks.run(claim)
    claim.refresh_from_db()
    return claim


def in_committee(world, **options):
    claim = under_review(world, **options)
    with world.as_user(world.specialist):
        committee.send(claim)
    claim.refresh_from_db()
    return claim


def approved(world, **options):
    claim = in_committee(world, **options)
    for user in (world.secretary, world.member):
        with world.as_user(user):
            committee.vote(claim, "approve")
    claim.refresh_from_db()
    return claim


def page(response, status=200):
    __tracebackhide__ = True
    assert response.status_code == status, (response.status_code, response.get("Location"))
    return response.content.decode()
