from django.db import models

from apps.core.crypto import EncryptedTextField
from apps.tenants.models import TenantModel, tenant_file


def mail_path(instance, filename):
    return tenant_file(instance, "mail", ".eml")


class Mailbox(TenantModel):
    class Purpose(models.TextChoices):
        BANK = "bank_notices", "Bank xatlari"
        RELATIVES = "relatives", "Qarindoshlar hujjatlari"

    name = models.CharField("Nomi", max_length=100)
    purpose = models.CharField("Vazifasi", max_length=20, choices=Purpose.choices, default=Purpose.BANK)
    imap_host = models.CharField("IMAP server", max_length=200, default="imap.gmail.com")
    port = models.PositiveIntegerField("Port", default=993)
    use_ssl = models.BooleanField("SSL", default=True)
    username = models.CharField("Login", max_length=200)
    password = EncryptedTextField("Parol", default="")
    folder = models.CharField("Papka", max_length=100, default="INBOX")
    is_active = models.BooleanField("Faol", default=True)
    uid_validity = models.CharField(max_length=30, blank=True, editable=False)
    last_uid = models.PositiveBigIntegerField(default=0, editable=False)
    last_polled_at = models.DateTimeField(null=True, editable=False)
    last_error = models.CharField(max_length=300, blank=True, editable=False)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class IntakeItem(TenantModel):
    class Status(models.TextChoices):
        NEW = "new", "Yangi"
        LINKED = "linked", "Biriktirilgan"
        IGNORED = "ignored", "E'tiborsiz qoldirilgan"

    channel = models.CharField(max_length=20, default="email")
    mailbox = models.ForeignKey(Mailbox, on_delete=models.SET_NULL, null=True, related_name="items")
    sender = models.CharField(max_length=300, blank=True)
    subject = models.CharField(max_length=500, blank=True)
    body = models.TextField(blank=True)
    received_at = models.DateTimeField()
    message_id = models.CharField(max_length=500, blank=True)
    raw = models.FileField(upload_to=mail_path, null=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)
    linked_claim = models.ForeignKey("claims.Claim", on_delete=models.SET_NULL, null=True, related_name="intake_items")
    matched_policy = models.ForeignKey("policies.Policy", on_delete=models.SET_NULL, null=True, related_name="+")
    match_note = models.CharField(max_length=200, blank=True)
    problems = models.JSONField(default=list)  # attachments that could not be saved

    class Meta:
        ordering = ["-received_at"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "message_id"], condition=~models.Q(message_id=""),
                                    name="mail_once"),
        ]

    def __str__(self):
        return self.subject or "(mavzusiz)"
