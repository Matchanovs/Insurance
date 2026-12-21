from django.db import models

from apps.claims.models import ClaimType
from apps.tenants.models import TenantModel


def template_path(instance, filename):
    import uuid

    return f"{instance.tenant_id}/templates/{uuid.uuid4().hex}.docx"


def protocol_path(instance, filename):
    import uuid

    return f"{instance.tenant_id}/protocols/{uuid.uuid4().hex}{'.pdf' if filename.endswith('.pdf') else '.docx'}"


class ProtocolTemplate(TenantModel):
    class Decision(models.TextChoices):
        APPROVE = "approve", "Tasdiqlash"
        REJECT = "reject", "Rad etish"

    product = models.ForeignKey("policies.Product", on_delete=models.PROTECT, related_name="+",
                                verbose_name="Mahsulot")
    claim_type = models.CharField("Da'vo turi", max_length=20, choices=ClaimType.choices)
    decision = models.CharField("Qaror", max_length=20, choices=Decision.choices, default=Decision.APPROVE)
    file = models.FileField("Word shablon (.docx)", upload_to=template_path)
    version = models.PositiveIntegerField(default=1, editable=False)
    note = models.CharField("Izoh", max_length=200, blank=True)
    is_active = models.BooleanField("Amaldagi", default=True)

    class Meta:
        ordering = ["claim_type", "decision", "-version"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "product", "claim_type", "decision", "version"],
                                    name="protocol_template_version"),
            models.UniqueConstraint(fields=["tenant", "product", "claim_type", "decision"],
                                    condition=models.Q(is_active=True), name="protocol_template_one_active"),
        ]

    def __str__(self):
        return f"{self.get_claim_type_display()}, {self.get_decision_display().lower()}, {self.version}-versiya"


class ProtocolDocument(TenantModel):
    class Kind(models.TextChoices):
        DRAFT = "draft", "Loyiha"
        UPLOADED = "uploaded_final", "Qo'lda tuzatilgan"
        FROZEN = "frozen", "Yakuniy"
        REJECTION = "rejection", "Rad etish qarori"

    claim = models.ForeignKey("claims.Claim", on_delete=models.PROTECT, related_name="protocols")
    round_no = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=20, choices=Kind.choices)
    template = models.ForeignKey(ProtocolTemplate, on_delete=models.PROTECT, null=True, related_name="+")
    file = models.FileField(upload_to=protocol_path)
    pdf = models.FileField(upload_to=protocol_path, null=True, blank=True)
    pdf_failed = models.BooleanField(default=False)
    sha256 = models.CharField(max_length=64)
    facts_hash = models.CharField(max_length=64)
    text = models.TextField()

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["claim"], condition=models.Q(kind="frozen"), name="one_frozen_protocol"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()}, {self.round_no}-tur"

    def save(self, *args, **kwargs):
        # only the PDF preview may be added later; the document itself never changes
        if not self._state.adding and set(kwargs.get("update_fields") or ["*"]) - {"pdf", "pdf_failed"}:
            raise TypeError("Protocol documents are immutable")
        super().save(*args, **kwargs)
