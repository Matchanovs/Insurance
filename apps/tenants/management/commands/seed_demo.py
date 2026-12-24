"""A company with invented data to try the platform on. Only for a local installation."""
import io
import secrets
from datetime import date, timedelta
from decimal import Decimal
from email.message import EmailMessage
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont

from apps.accounts.models import Role, User
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .bootstrap_tenant import create_tenant

COMPANY = "Namuna Hayot (demo)"
FAKE = Path(settings.BASE_DIR) / "samples" / "fake"
STAFF = [  # attribute, login, name, Cyrillic short name, Cyrillic position, roles
    ("specialist", "mutaxassis", "Sardor Hujjatov", "С.Ҳужжатов", "Суғурта даъволари бўйича мутахассис",
     [Role.SPECIALIST]),
    ("secretary", "kotib", "Malika Bayonova", "М.Баёнова", "Ҳуқуқшунос", [Role.SECRETARY, Role.COMMITTEE]),
    ("chair", "rais", "Rustam Qarorov", "Р.Қароров", "Бош директор", [Role.COMMITTEE]),
    ("finance", "moliya", "Gulnora To'lovova", "Г.Тўловова", "Бош бухгалтер", [Role.FINANCE]),
    ("viewer", "kuzatuvchi", "Bek Nazarov", "Б.Назаров", "Аудитор", [Role.VIEWER]),
]


def placeholder(text, n):
    image = Image.new("RGB", (900, 1200), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((30, 30, 870, 1170), outline="#889", width=3)
    draw.text((80, 520), f"NAMUNA {n}", fill="#334", font=ImageFont.load_default(60))
    draw.text((80, 620), text.encode("ascii", "ignore").decode(), fill="#334", font=ImageFont.load_default(32))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=80)
    return out.getvalue()


class Command(BaseCommand):
    help = "O'ylab topilgan ma'lumotlar bilan sinov kompaniyasini yaratadi (mahalliy kompyuterda yoki DEMO=1 muhitida)"

    def add_arguments(self, parser):
        parser.add_argument("--if-missing", action="store_true", help="kompaniya bor bo'lsa, hech narsa qilmaydi")

    def handle(self, **options):
        if not (settings.DEBUG or settings.DEMO):
            raise CommandError("Bu buyruq serverda ishlamaydi (DEBUG=0).")
        if Tenant.objects.filter(name=COMPANY).exists() or User.objects.filter(username="demo.admin").exists():
            if options["if_missing"]:
                return
            raise CommandError("Sinov kompaniyasi allaqachon bor.")
        password = settings.DEMO_PASSWORD or f"demo-{secrets.token_hex(5)}"
        with transaction.atomic():
            Demo(password).build()
        shown = "DEMO_PASSWORD dagi" if settings.DEMO_PASSWORD else password  # never put a chosen password in logs
        self.stdout.write(self.style.SUCCESS(f"Tayyor: {COMPANY}. Hamma uchun bitta parol: {shown}"))
        self.stdout.write("  demo.admin (administrator)")
        for _, login, name, *_, roles in STAFF:
            self.stdout.write(f"  demo.{login} ({name}: {', '.join(Role(r).label for r in roles)})")


class Demo:
    def __init__(self, password):
        self.tenant, self.admin = create_tenant(COMPANY, "Demo Administrator", "demo.admin", password, [Role.ADMIN])
        self.tenant.legal_name_cyrillic = "«Намуна Ҳаёт» суғурта компанияси АЖ"
        self.tenant.city_cyrillic = "Тошкент ш."
        self.tenant.address_cyrillic = "Тошкент ш., Намуна кўчаси, 1-уй"
        self.tenant.save()
        for attr, login, name, short, position, roles in STAFF:
            setattr(self, attr, User.objects.create_user(
                f"demo.{login}", password, self.tenant, full_name=name, roles=roles, short_name_cyrillic=short,
                position_cyrillic=position))

    def as_(self, user):
        return tenant_context(self.tenant, user, "web")

    def build(self):
        from apps.committee.models import CommitteeConfig, CommitteeMember
        from apps.policies.models import Product

        with self.as_(self.admin):
            Product.objects.update(rules_approved_date=date(2024, 1, 15), offer_approved_date=date(2024, 2, 1))
            self.product = Product.objects.get(code="credit_life")
            config, _ = CommitteeConfig.objects.update_or_create(product=self.product, defaults={
                "finance_director_short_name": "Б.Молиев", "chief_accountant_short_name": "Г.Тўловова",
                "control_person_short_name": "Н.Назоратов"})
            CommitteeMember.objects.create(config=config, user=self.chair, role="chair", order=1)
            CommitteeMember.objects.create(config=config, user=self.secretary, role="secretary", order=2)
        self.import_policies()
        self.bank_letter()
        self.claim("NM 0010005", "docs")
        self.claim("NM 0010006", "review")
        self.claim("NM 0010007", "committee")
        self.claim("NM 0010008", "approved")
        self.claim("NM 0010009", "paid", claim_type="disability")

    def import_policies(self):
        from apps.policies import importer
        from apps.policies.models import PolicyImport

        with self.as_(self.specialist):
            job = PolicyImport(product=self.product, filename="policies.xlsx", created_by=self.specialist)
            job.file.save("policies.xlsx", ContentFile((FAKE / "policies.xlsx").read_bytes()), save=False)
            with job.file.open("rb") as f:
                header, *_ = importer.header_and_preview(f, "policies.xlsx")
            job.mapping = importer.guess_mapping(header)
            job.save()
            job.report, job.status = importer.run_import(job), PolicyImport.Status.DONE
            job.save()
            if job.report["error_count"]:
                raise CommandError(f"Polislar importida xato: {job.report}")

    def bank_letter(self):
        from apps.intake.models import Mailbox
        from apps.intake.services import receive

        message = EmailMessage()
        message["From"], message["Subject"] = "claims@namunabank.test", "Qarz oluvchi vafoti haqida ma'lumotnoma"
        message["Message-ID"] = f"<{secrets.token_hex(8)}@namunabank.test>"
        message.set_content("Assalomu alaykum. Ilovada qarz oluvchining vafoti haqidagi xat.")
        message.add_attachment((FAKE / "bank_notice.pdf").read_bytes(), maintype="application", subtype="pdf",
                               filename="xat.pdf")
        with self.as_(self.admin):
            box = Mailbox.objects.create(name="Bank xatlari (demo)", imap_host="imap.example.test",
                                         username="demo", is_active=False)
        with tenant_context(self.tenant):
            receive(message.as_bytes(), box)

    def claim(self, policy_number, goal, claim_type="death"):
        from apps.checks import services as checks
        from apps.claims import services as claims
        from apps.claims.models import LoanDebt, Status
        from apps.committee import services as committee
        from apps.documents import services as documents
        from apps.finance import services as finance
        from apps.policies.models import Policy
        from apps.protocols import services as protocols

        today = timezone.localdate()
        with self.as_(self.specialist):
            policy = Policy.objects.get(policy_number=policy_number)
            claim = claims.create_claim(policy, claim_type, applicant_name="Namunayeva Lola",
                                        applicant_relation="turmush o'rtog'i")
            for n, item in enumerate(documents.checklist_items(claim)):
                if item.required and not (goal == "docs" and n % 2):
                    data = placeholder(f"{item.doc_type}  {policy_number}", n + 1)
                    documents.review(documents.upload(claim, data, f"{item.doc_type}.jpg", item.doc_type).pk, True)
            if goal == "docs":
                return
            event = max(policy.period_start + timedelta(days=60), date(2026, 1, 15))
            values = {
                "insured_full_name": claims.cyrillic(policy.insured_full_name),
                "insured_birth_date": policy.insured_birth_date, "insured_address": "Тошкент ш., Боғ кўчаси, 7-уй",
                "event_date": event, "cause_text": "ўткир юрак етишмовчилиги",
                "certificate_full_name": claims.cyrillic(policy.insured_full_name),
                "registry_office": "Намуна тумани ФҲДЁ бўлими", "registry_act_date": event + timedelta(days=2),
                "death_certificate_number": "I-TN № 0000000", "death_certificate_date": event + timedelta(days=2),
                "applicant_full_name": "Намунаева Лола", "applicant_relation": "турмуш ўртоғи",
                "application_date": event + timedelta(days=12), "contract_number": policy.contract_number,
                "contract_date": policy.contract_date, "policy_number": policy.policy_number,
                "period_start": policy.period_start, "period_end": policy.period_end,
                "sum_insured": policy.sum_insured, "premium": policy.premium,
                "premium_paid_date": policy.premium_paid_date, "beneficiary_name": claims.cyrillic(
                    policy.beneficiary.name), "notice_bank_name": policy.beneficiary.name,
                "bank_notice_date": event + timedelta(days=10), "protocol_date": today, "meeting_time": "15:00",
                "tmek_office": "Намуна туманлараро ТМЭК", "tmek_number": "77", "tmek_date": event,
                "disability_group": "I"}
            claims.save_facts(claim, values, set(values))
            principal = (policy.sum_insured * Decimal("0.4")).quantize(Decimal("0.01"))
            interest = Decimal("24124.19")
            claims.save_loan(claim, LoanDebt(
                loan_contract_number=policy.loan_contract_number, loan_amount=policy.sum_insured,
                principal_balance=principal, interest=interest, total_stated=principal + interest))
            checks.tick_exclusions(claim, checks.config()["EXCLUSIONS_REVIEWED"]["params"]["items"])
            protocols.make_draft(claim)
            checks.run(claim)
            if goal == "review":
                return
            committee.send(claim)
        if goal == "committee":
            return
        for user in (self.secretary, self.chair):
            with self.as_(user):
                committee.vote(claim, "approve")
        claim.refresh_from_db()
        if claim.status != Status.APPROVED:
            raise CommandError(f"{claim.code}: kutilmagan holat {claim.status}")
        if goal == "paid":
            with self.as_(self.finance):
                finance.register_payment(claim, claim.payout_amount, today, "1001")
