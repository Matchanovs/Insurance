from django.db import models

from apps.core.crypto import EncryptedTextField
from apps.tenants.models import TenantModel


class ClaimType(models.TextChoices):
    DEATH = "death", "O'lim"
    DISABILITY = "disability", "I guruh nogironlik"


class Status(models.TextChoices):
    DOCS_COLLECTING = "DOCS_COLLECTING", "Hujjat yig'ilmoqda"
    UNDER_REVIEW = "UNDER_REVIEW", "Ko'rib chiqilmoqda"
    COMMITTEE_REVIEW = "COMMITTEE_REVIEW", "Qo'mitada"
    APPROVED = "APPROVED", "Tasdiqlangan"
    REJECTED = "REJECTED", "Rad etilgan"
    PAID = "PAID", "To'langan"
    CLOSED = "CLOSED", "Yopilgan"


class Party(TenantModel):
    full_name = models.CharField("F.I.Sh.", max_length=200)
    birth_date = models.DateField("Tug'ilgan sana", null=True, blank=True)
    pinfl = EncryptedTextField("PINFL", blank=True, default="")
    passport = EncryptedTextField("Pasport", blank=True, default="")
    address = models.CharField("Manzil", max_length=300, blank=True)
    phones = models.CharField("Telefonlar", max_length=200, blank=True, help_text="Vergul bilan ajrating")
    telegram_chat_id = models.BigIntegerField(null=True, blank=True, editable=False)

    def __str__(self):
        return self.full_name


class Claim(TenantModel):
    code = models.CharField(max_length=20)
    product = models.ForeignKey("policies.Product", on_delete=models.PROTECT, related_name="+")
    claim_type = models.CharField("Da'vo turi", max_length=20, choices=ClaimType.choices, default=ClaimType.DEATH)
    policy = models.ForeignKey("policies.Policy", on_delete=models.PROTECT, related_name="claims")
    policy_snapshot = models.JSONField(default=dict)  # policy fields as they were when the claim was opened
    insured = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="+")
    applicant = models.ForeignKey(Party, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    applicant_relation = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DOCS_COLLECTING)
    status_since = models.DateTimeField()
    sla_due_at = models.DateTimeField(null=True)
    assigned_to = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, blank=True,
                                    related_name="+")
    round_no = models.PositiveSmallIntegerField(default=1)
    protocol_number = models.CharField(max_length=80, blank=True)
    protocol_date = models.DateField(null=True)
    payout_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True)
    rejection_reason = models.TextField(blank=True)
    last_reminder_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "code"], name="claim_code_unique"),
            models.UniqueConstraint(fields=["tenant", "protocol_number"], condition=~models.Q(protocol_number=""),
                                    name="protocol_number_unique"),
        ]
        indexes = [models.Index(fields=["tenant", "status", "sla_due_at"])]

    def __str__(self):
        return self.code

    @property
    def is_overdue(self):
        from django.utils import timezone

        return bool(self.sla_due_at and self.sla_due_at < timezone.now())

    @property
    def editable(self):
        """Facts, documents and debts may change only before the committee sees them."""
        return self.status in (Status.DOCS_COLLECTING, Status.UNDER_REVIEW)


class ClaimTransition(TenantModel):
    """Every status change, for stage durations and the timeline."""

    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="transitions")
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20, choices=Status.choices)
    comment = models.TextField(blank=True)
    seconds_in_previous = models.PositiveBigIntegerField(null=True)

    class Meta:
        ordering = ["created_at"]


class ClaimFact(TenantModel):
    """One protocol field of a claim: its value, where it came from and who confirmed it (SPEC ClaimFacts)."""

    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="facts")
    field = models.CharField(max_length=50)
    value = models.TextField(blank=True)  # ISO for dates, plain decimal text for money
    source = models.CharField(max_length=100, blank=True)
    source_document = models.ForeignKey("documents.Document", on_delete=models.SET_NULL, null=True, related_name="+")
    confirmed_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, related_name="+")
    confirmed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["claim", "field"], name="fact_unique")]


class LoanDebt(TenantModel):
    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="loans")
    loan_contract_number = models.CharField("Kredit shartnomasi raqami", max_length=80)
    loan_amount = models.DecimalField("Kredit summasi", max_digits=18, decimal_places=2)
    principal_balance = models.DecimalField("Asosiy qarz qoldig'i", max_digits=18, decimal_places=2)
    interest = models.DecimalField("Hisoblangan foiz", max_digits=18, decimal_places=2)
    total_stated = models.DecimalField("Bank ko'rsatgan jami", max_digits=18, decimal_places=2)
    statement_date = models.DateField("Ma'lumotnoma sanasi", null=True, blank=True)
    order = models.PositiveSmallIntegerField(default=0)
    source_document = models.ForeignKey("documents.Document", on_delete=models.SET_NULL, null=True, editable=False,
                                        related_name="+")
    confirmed = models.BooleanField(default=False, editable=False)  # a person has checked the amounts

    class Meta:
        ordering = ["order", "created_at"]

    def __str__(self):
        return self.loan_contract_number

    @property
    def total_computed(self):
        return self.principal_balance + self.interest

    @property
    def difference(self):
        return self.total_stated - self.total_computed


class Note(TenantModel):
    class Kind(models.TextChoices):
        CALL = "call", "Telefon qo'ng'irog'i"
        INTERNAL = "internal", "Ichki izoh"

    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="notes")
    kind = models.CharField("Turi", max_length=20, choices=Kind.choices, default=Kind.INTERNAL)
    text = models.TextField("Matn", max_length=4000)

    class Meta:
        ordering = ["-created_at"]


class PendingAction(TenantModel):
    """Something an AI assistant prepared; a person must confirm it in the web UI before it happens."""

    class Status(models.TextChoices):
        WAITING = "waiting", "Kutilmoqda"
        CONFIRMED = "confirmed", "Tasdiqlangan"
        DECLINED = "declined", "Rad etilgan"

    claim = models.ForeignKey(Claim, on_delete=models.CASCADE, related_name="pending_actions")
    kind = models.CharField(max_length=30, default="send_reminder")
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.WAITING)
    decided_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, related_name="+")
    decided_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-created_at"]
