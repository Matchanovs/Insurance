import uuid
from pathlib import PurePath

from django.db import models

from apps.tenants.models import TenantModel


def document_path(instance, filename):
    # never the original name on disk: it may hold personal data or odd characters
    return f"{instance.tenant_id}/documents/{uuid.uuid4().hex}{PurePath(filename).suffix.lower()[:6]}"


class ChecklistTemplate(TenantModel):
    product = models.ForeignKey("policies.Product", on_delete=models.CASCADE, related_name="+")
    claim_type = models.CharField(max_length=20)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "product", "claim_type"], name="checklist_unique")]


class ChecklistItem(TenantModel):
    template = models.ForeignKey(ChecklistTemplate, on_delete=models.CASCADE, related_name="items")
    doc_type = models.SlugField(max_length=50)
    label = models.CharField(max_length=200)
    help = models.CharField(max_length=500, blank=True)
    required = models.BooleanField(default=True)
    from_relative = models.BooleanField(default=True)  # shown in the Telegram bot
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "label"]
        constraints = [models.UniqueConstraint(fields=["template", "doc_type"], name="checklist_item_unique")]

    def __str__(self):
        return self.label


class Document(TenantModel):
    class Review(models.TextChoices):
        PENDING = "pending", "Tekshirilmagan"
        ACCEPTED = "accepted", "Qabul qilingan"
        REJECTED = "rejected", "Rad etilgan"

    class Ocr(models.TextChoices):
        WAITING = "waiting", "O'qilmoqda"
        DONE = "done", "O'qildi"
        FAILED = "failed", "O'qib bo'lmadi"

    claim = models.ForeignKey("claims.Claim", on_delete=models.CASCADE, null=True, related_name="documents")
    intake_item = models.ForeignKey("intake.IntakeItem", on_delete=models.SET_NULL, null=True,
                                    related_name="documents")
    doc_type = models.CharField(max_length=50, blank=True)
    file = models.FileField(upload_to=document_path)
    original_name = models.CharField(max_length=200)
    mime = models.CharField(max_length=50)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    channel = models.CharField(max_length=20, default="web")
    ocr_status = models.CharField(max_length=20, choices=Ocr.choices, default=Ocr.WAITING)
    ocr_text = models.TextField(blank=True)
    ocr_lang = models.CharField(max_length=20, blank=True)
    extracted = models.JSONField(default=dict)
    review_status = models.CharField(max_length=20, choices=Review.choices, default=Review.PENDING)
    rejection_reason = models.CharField(max_length=500, blank=True)
    reviewed_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, related_name="+")

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(fields=["claim", "sha256"], name="document_once_per_claim"),
        ]

    def __str__(self):
        return self.original_name

    @property
    def is_image(self):
        return self.mime.startswith("image/")
