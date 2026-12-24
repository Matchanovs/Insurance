from django.db import models

from apps.core.crypto import EncryptedTextField
from apps.core.text import name_key, search_key
from apps.tenants.models import TenantModel, tenant_file

DEFAULT_CLAUSES = {
    "event_clause": "4-бўлими 4.1 (б)",
    "disability_event_clause": "4-бўлими 4.1 (в)",
    "exclusion_clause": "5.1",
    "payout_clause": "13.1",
    "offer_payout_clause": "8.1",
}


class Product(TenantModel):
    code = models.SlugField("Kod", max_length=50)
    name = models.CharField("Nomi", max_length=200)
    name_cyrillic = models.CharField("Bayonnomadagi nomi (kirillcha)", max_length=300, blank=True)
    rules_title = models.CharField("Sug'urta qoidalari nomi (kirillcha)", max_length=300, blank=True)
    rules_approved_date = models.DateField("Qoidalar tasdiqlangan sana", null=True, blank=True)
    offer_approved_date = models.DateField("Oferta tasdiqlangan sana", null=True, blank=True)
    clauses = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField("Faol", default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["tenant", "code"], name="product_code_unique")]

    def __str__(self):
        return self.name

    def clause(self, key):
        return self.clauses.get(key) or DEFAULT_CLAUSES.get(key, "")


class Bank(TenantModel):
    name = models.CharField("Nomi (polisda yozilganidek)", max_length=200)
    name_key = models.CharField(max_length=200, editable=False)
    notice_emails = models.TextField(
        "Xat keladigan manzillar", blank=True, help_text="Har qatorda bittadan, masalan: claims@bank.uz yoki @bank.uz"
    )
    contacts = models.TextField("Aloqa ma'lumotlari", blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["tenant", "name_key"], name="bank_name_unique")]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name_key = bank_key(self.name)
        super().save(*args, **kwargs)


def bank_key(name: str) -> str:
    """«TBC Bank» АТБ, "TBC BANK" ATB and ATB TBC Bank are one bank."""
    drop = {"atb", "aj", "ao", "xatb", "aitb", "atib", "oatb", "mchj", "xk", "jscb", "jsc", "akb"}
    words = [w for w in name_key(name).split() if w not in drop]
    return " ".join(words)[:200]


class Policy(TenantModel):
    class Status(models.TextChoices):
        ACTIVE = "active", "Amalda"
        EXPIRED = "expired", "Muddati tugagan"
        CANCELLED = "cancelled", "Bekor qilingan"

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="policies", verbose_name="Mahsulot")
    policy_number = models.CharField("Polis raqami", max_length=80)
    contract_number = models.CharField("Shartnoma raqami", max_length=80, blank=True)
    contract_date = models.DateField("Shartnoma sanasi", null=True, blank=True)
    period_start = models.DateField("Sug'urta davri boshi", null=True, blank=True)
    period_end = models.DateField("Sug'urta davri oxiri", null=True, blank=True)
    insured_full_name = models.CharField("Sug'urtalangan shaxs", max_length=200)
    insured_birth_date = models.DateField("Tug'ilgan sanasi", null=True, blank=True)
    insured_pinfl = EncryptedTextField("PINFL", blank=True, default="")
    sum_insured = models.DecimalField("Sug'urta puli", max_digits=18, decimal_places=2)
    premium = models.DecimalField("Sug'urta mukofoti", max_digits=18, decimal_places=2, null=True, blank=True)
    premium_paid_date = models.DateField("Mukofot to'langan sana", null=True, blank=True)
    beneficiary = models.ForeignKey(Bank, on_delete=models.PROTECT, null=True, blank=True, related_name="policies",
                                    verbose_name="Naf oluvchi bank")
    loan_contract_number = models.CharField("Kredit shartnomasi raqami", max_length=80, blank=True)
    status = models.CharField("Holati", max_length=20, choices=Status.choices, default=Status.ACTIVE)
    source = models.CharField(max_length=20, default="import", editable=False)
    search = models.TextField(editable=False, default="")
    name_key = models.CharField(max_length=200, editable=False, default="")

    class Meta:
        ordering = ["-contract_date", "policy_number"]
        constraints = [models.UniqueConstraint(fields=["tenant", "policy_number"], name="policy_number_unique")]
        indexes = [
            models.Index(fields=["tenant", "loan_contract_number"]),
            models.Index(fields=["tenant", "name_key"]),
        ]

    def __str__(self):
        return self.policy_number

    def refresh_search(self):
        self.name_key = name_key(self.insured_full_name)[:200]
        self.search = " | ".join(search_key(x) for x in (
            self.policy_number, self.contract_number, self.loan_contract_number, self.insured_full_name))

    def save(self, *args, **kwargs):
        self.refresh_search()
        super().save(*args, **kwargs)


def import_path(instance, filename):
    return tenant_file(instance, "imports", ".csv" if filename.lower().endswith(".csv") else ".xlsx")


class PolicyImport(TenantModel):
    class Status(models.TextChoices):
        MAPPING = "mapping", "Ustunlar tanlanmoqda"
        RUNNING = "running", "Yuklanmoqda"
        DONE = "done", "Yakunlandi"
        FAILED = "failed", "Xato"

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="+")
    file = models.FileField(upload_to=import_path)
    filename = models.CharField(max_length=200)
    mapping = models.JSONField(default=dict)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.MAPPING)
    report = models.JSONField(default=dict)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.filename


class ImportMapping(TenantModel):
    """Column mapping remembered from the last import of the same product."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="+")
    mapping = models.JSONField(default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "product"], name="import_mapping_unique")]
